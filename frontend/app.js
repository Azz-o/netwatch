(() => {
  const VIEW_TITLES = {
    overview: "Network Overview",
    inventory: "Device Inventory",
    monitoring: "Monitoring & Analytics",
    events: "Network Events & Alerts",
    settings: "System Settings",
  };

  const state = {
    activeView: "overview",
    devices: [],
    availabilityReports: [],
    selectedDeviceMac: null,
    renameMac: null,
    refreshTimer: null,
    latencyChart: null,
    availabilityChart: null,
  };

  function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#039;");
  }

  function showToast(message, type = "ok") {
    const container = document.getElementById("toast-container");
    const toast = document.createElement("div");
    toast.className = `toast ${type === "error" ? "error" : ""}`;
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => toast.remove(), 4200);
  }

  async function apiFetch(path, options = {}) {
    const response = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    if (response.status === 204) return null;
    let payload = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    if (!response.ok) {
      const detail = payload && payload.detail ? payload.detail : `HTTP ${response.status}`;
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return payload;
  }

  function formatTimestamp(iso) {
    if (!iso) return "-";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "-";
    return date.toLocaleString(undefined, {
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  function formatShortTime(iso) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleTimeString(undefined, {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  function ipv4ToNumber(ip) {
    return ip.split(".").reduce((acc, octet) => (acc << 8) + Number(octet), 0) >>> 0;
  }

  function deviceDisplayName(device) {
    return device.custom_name || device.hostname || device.ip_address;
  }

  function formatProbeBadge(method) {
    if (!method) return "";
    const normalized = String(method).toLowerCase();
    if (normalized === "arp") {
      return ' <span class="badge warning" title="Measured via Layer-2 ARP fallback (not ICMP RTT)">ARP</span>';
    }
    if (normalized === "icmp") {
      return ' <span class="badge neutral" title="Measured via ICMP Echo RTT">ICMP</span>';
    }
    return ' <span class="badge neutral" title="Simulated probe measurement">SIM</span>';
  }

  function switchView(viewName) {
    state.activeView = viewName;
    document.getElementById("view-title").textContent = VIEW_TITLES[viewName] || "NetWatch";

    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === viewName);
    });
    document.querySelectorAll(".view").forEach((section) => {
      section.classList.toggle("active", section.id === `view-${viewName}`);
    });

    if (viewName === "monitoring") {
      renderAvailabilityChart();
      loadSelectedDeviceLatency();
    } else if (viewName === "events") {
      loadEvents();
    } else if (viewName === "settings") {
      loadSettings();
    }
  }

  async function loadHealth() {
    const dot = document.getElementById("health-dot");
    const label = document.getElementById("health-label");
    try {
      const health = await apiFetch("/api/health");
      dot.className = `status-dot ${health.scheduler_running ? "online" : "degraded"}`;
      label.textContent = health.scheduler_running ? "Scheduler Active" : "Scheduler Paused";
      document.getElementById("provider-meta").textContent =
        `disc:${health.discovery_mode} | mon:${health.monitoring_mode}`;
      document.getElementById("cycles-meta").textContent =
        `cycles: ${health.cycles_completed} | scans: ${health.discovery_scans_completed}`;
    } catch {
      dot.className = "status-dot offline";
      label.textContent = "API Unreachable";
    }
  }

  async function loadOverview() {
    const [overview, reports, eventsResp] = await Promise.all([
      apiFetch("/api/overview"),
      apiFetch("/api/analytics/availability?sort_worst_first=true"),
      apiFetch("/api/events?limit=6"),
    ]);

    state.availabilityReports = reports;

    document.getElementById("kpi-total").textContent = overview.total_devices;
    document.getElementById("kpi-unknown").textContent = `${overview.unknown_devices} unknown`;
    document.getElementById("kpi-online").textContent = overview.online_devices;
    document.getElementById("kpi-degraded").textContent = `${overview.degraded_devices} degraded`;
    document.getElementById("kpi-offline").textContent = overview.offline_devices;
    document.getElementById("kpi-events").textContent = `${overview.recent_events_24h} events (24h)`;
    document.getElementById("kpi-rtt").textContent =
      overview.average_rtt_ms !== null ? `${overview.average_rtt_ms.toFixed(1)} ms` : "-";
    document.getElementById("kpi-availability").textContent =
      overview.overall_availability_pct !== null
        ? `Uptime: ${overview.overall_availability_pct.toFixed(1)}%`
        : "Uptime: -";

    const worstBox = document.getElementById("overview-worst-list");
    if (!reports.length) {
      worstBox.innerHTML =
        '<div class="empty-state">No devices discovered yet. Click <strong>Discover Network</strong> to scan your subnet.</div>';
    } else {
      worstBox.innerHTML = reports
        .slice(0, 6)
        .map((r) => {
          const avail = r.availability_pct !== null ? `${r.availability_pct.toFixed(1)}%` : "No checks";
          const rtt = r.avg_rtt_ms !== null ? `${r.avg_rtt_ms.toFixed(1)} ms` : "-";
          const metricLabel = r.last_probe_method === "arp" ? "Avg ARP resp" : "Avg ICMP RTT";
          return `
            <div class="list-row">
              <div class="list-row-main">
                <span class="list-row-title">${escapeHtml(deviceDisplayName(r))} <span class="mono list-row-sub">(${escapeHtml(r.ip_address)})</span></span>
                <span class="list-row-sub">${escapeHtml(r.vendor || "Unknown vendor")} | ${escapeHtml(metricLabel)}: ${escapeHtml(rtt)}</span>
              </div>
              <div class="row-actions">
                <span class="badge ${escapeHtml(r.status)}">${escapeHtml(avail)}</span>
              </div>
            </div>
          `;
        })
        .join("");
    }

    const evtBox = document.getElementById("overview-events-list");
    if (!eventsResp.events.length) {
      evtBox.innerHTML = '<div class="empty-state">No network events recorded yet.</div>';
    } else {
      evtBox.innerHTML = eventsResp.events
        .map(
          (evt) => `
          <div class="list-row">
            <div class="list-row-main">
              <span class="list-row-title">${escapeHtml(evt.message)}</span>
              <span class="list-row-sub mono">${escapeHtml(formatTimestamp(evt.created_at))}</span>
            </div>
            <span class="badge ${escapeHtml(evt.severity)}">${escapeHtml(evt.severity)}</span>
          </div>
        `
        )
        .join("");
    }
  }

  async function loadDevices() {
    const statusFilter = document.getElementById("inv-status-filter").value;
    const search = document.getElementById("inv-search").value.trim();
    const params = new URLSearchParams();
    if (statusFilter) params.set("status", statusFilter);
    if (search) params.set("search", search);

    const query = params.toString() ? `?${params.toString()}` : "";
    const resp = await apiFetch(`/api/devices${query}`);
    state.devices = resp.devices;

    renderInventoryTable();
    syncDeviceSelector();
  }

  function renderInventoryTable() {
    const tbody = document.getElementById("inventory-tbody");
    const sortBy = document.getElementById("inv-sort").value;

    const sorted = [...state.devices].sort((a, b) => {
      if (sortBy === "status") return a.status.localeCompare(b.status);
      if (sortBy === "vendor") return (a.vendor || "zzz").localeCompare(b.vendor || "zzz");
      if (sortBy === "rtt") {
        const ra = a.last_rtt_ms ?? Number.POSITIVE_INFINITY;
        const rb = b.last_rtt_ms ?? Number.POSITIVE_INFINITY;
        return ra - rb;
      }
      return ipv4ToNumber(a.ip_address) - ipv4ToNumber(b.ip_address);
    });

    if (!sorted.length) {
      tbody.innerHTML = `
        <tr>
          <td colspan="8">
            <div class="empty-state">No matching devices found.</div>
          </td>
        </tr>
      `;
      return;
    }

    tbody.innerHTML = sorted
      .map((d) => {
        const namePart = d.custom_name
          ? `<strong>${escapeHtml(d.custom_name)}</strong>${
              d.hostname ? `<div class="list-row-sub">${escapeHtml(d.hostname)}</div>` : ""
            }`
          : escapeHtml(d.hostname || "-");
        const macFlags = d.is_randomized_mac
          ? ' <span class="badge warning" title="Locally Administered / Randomized MAC">Rand</span>'
          : "";
        const vendor = d.vendor
          ? escapeHtml(d.vendor)
          : d.is_randomized_mac
            ? '<span class="list-row-sub">Randomized MAC</span>'
            : '<span class="list-row-sub">Unknown</span>';
        const rttText = d.last_rtt_ms !== null ? `${d.last_rtt_ms.toFixed(1)} ms` : "-";
        const methodBadge = d.last_rtt_ms !== null ? formatProbeBadge(d.last_probe_method) : "";

        return `
          <tr>
            <td>
              <span class="badge ${escapeHtml(d.status)}">
                <span class="status-dot ${escapeHtml(d.status)}"></span>
                ${escapeHtml(d.status)}
              </span>
            </td>
            <td class="mono">${escapeHtml(d.ip_address)}</td>
            <td class="mono">${escapeHtml(d.mac_address)}${macFlags}</td>
            <td>${namePart}</td>
            <td>${vendor}</td>
            <td class="mono">${escapeHtml(rttText)}${methodBadge}</td>
            <td class="mono list-row-sub">${escapeHtml(formatTimestamp(d.last_seen_at))}</td>
            <td class="col-actions">
              <div class="row-actions">
                <button class="btn secondary small" data-action="chart" data-mac="${escapeHtml(d.mac_address)}">Chart</button>
                <button class="btn secondary small" data-action="rename" data-mac="${escapeHtml(d.mac_address)}">Rename</button>
                <button class="btn danger small" data-action="delete" data-mac="${escapeHtml(d.mac_address)}">Delete</button>
              </div>
            </td>
          </tr>
        `;
      })
      .join("");
  }

  function syncDeviceSelector() {
    const select = document.getElementById("chart-device-select");
    if (!state.devices.length) {
      select.innerHTML = '<option value="">No devices</option>';
      state.selectedDeviceMac = null;
      return;
    }

    if (
      !state.selectedDeviceMac ||
      !state.devices.some((d) => d.mac_address === state.selectedDeviceMac)
    ) {
      state.selectedDeviceMac = state.devices[0].mac_address;
    }

    select.innerHTML = state.devices
      .map(
        (d) =>
          `<option value="${escapeHtml(d.mac_address)}" ${
            d.mac_address === state.selectedDeviceMac ? "selected" : ""
          }>${escapeHtml(deviceDisplayName(d))} (${escapeHtml(d.ip_address)})</option>`
      )
      .join("");
  }

  async function loadSelectedDeviceLatency() {
    const emptyEl = document.getElementById("latency-empty");
    if (!state.selectedDeviceMac) {
      emptyEl.textContent = "Discover and monitor devices to view response time trends.";
      emptyEl.classList.remove("hidden");
      if (state.latencyChart) {
        state.latencyChart.destroy();
        state.latencyChart = null;
      }
      return;
    }

    if (typeof Chart === "undefined") {
      emptyEl.textContent = "Chart.js CDN unavailable offline.";
      emptyEl.classList.remove("hidden");
      return;
    }

    const points = await apiFetch(
      `/api/devices/${encodeURIComponent(state.selectedDeviceMac)}/latency?limit=60`
    );

    if (!points.length) {
      emptyEl.textContent = "No probe history for this device yet. Click Run Check.";
      emptyEl.classList.remove("hidden");
      if (state.latencyChart) {
        state.latencyChart.destroy();
        state.latencyChart = null;
      }
      return;
    }

    emptyEl.classList.add("hidden");
    const labels = points.map((p) => formatShortTime(p.checked_at));
    const icmpSeries = points.map((p) =>
      p.is_reachable && p.probe_method !== "arp" ? p.avg_rtt_ms : null
    );
    const arpSeries = points.map((p) =>
      p.is_reachable && p.probe_method === "arp" ? p.avg_rtt_ms : null
    );

    const hasIcmp = icmpSeries.some((v) => v !== null);
    const hasArp = arpSeries.some((v) => v !== null);
    const isSimulated = points.some((p) => p.probe_method === "simulated");

    const datasets = [];
    if (hasIcmp || !hasArp) {
      datasets.push({
        label: isSimulated ? "Simulated RTT (ms)" : "ICMP RTT (ms)",
        data: icmpSeries,
        borderColor: "#d94646",
        backgroundColor: "rgba(217, 70, 70, 0.14)",
        borderWidth: 2,
        pointRadius: 3,
        pointStyle: "circle",
        tension: 0.25,
        fill: true,
        spanGaps: false,
      });
    }
    if (hasArp) {
      datasets.push({
        label: "ARP Fallback Response (ms)",
        data: arpSeries,
        borderColor: "#e6a23c",
        backgroundColor: "rgba(230, 162, 60, 0.14)",
        borderWidth: 2,
        borderDash: [5, 4],
        pointRadius: 4,
        pointStyle: "rectRot",
        tension: 0.2,
        fill: false,
        spanGaps: false,
      });
    }

    const ctx = document.getElementById("latency-chart").getContext("2d");
    if (state.latencyChart) state.latencyChart.destroy();

    state.latencyChart = new Chart(ctx, {
      type: "line",
      data: { labels, datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { labels: { color: "#eceff4", usePointStyle: true } },
          tooltip: {
            callbacks: {
              label: (context) => {
                const value = context.parsed.y;
                if (value === null || value === undefined) return "";
                return `${context.dataset.label}: ${value.toFixed(2)} ms`;
              },
            },
          },
        },
        scales: {
          x: {
            ticks: { color: "#8b94a3", maxTicksLimit: 8 },
            grid: { color: "rgba(255,255,255,0.05)" },
          },
          y: {
            beginAtZero: true,
            ticks: { color: "#8b94a3" },
            grid: { color: "rgba(255,255,255,0.06)" },
            title: { display: true, text: "Milliseconds (ms)", color: "#8b94a3" },
          },
        },
      },
    });
  }

  function renderAvailabilityChart() {
    const emptyEl = document.getElementById("availability-empty");
    const countBadge = document.getElementById("availability-count");
    const reports = state.availabilityReports.filter((r) => r.availability_pct !== null);
    countBadge.textContent = `${reports.length} monitored`;

    if (!reports.length || typeof Chart === "undefined") {
      emptyEl.textContent =
        typeof Chart === "undefined"
          ? "Chart.js CDN unavailable offline."
          : "Run a discovery scan and health check to populate availability metrics.";
      emptyEl.classList.remove("hidden");
      if (state.availabilityChart) {
        state.availabilityChart.destroy();
        state.availabilityChart = null;
      }
      return;
    }

    emptyEl.classList.add("hidden");
    const labels = reports.map((r) => `${deviceDisplayName(r)} (${r.ip_address})`);
    const values = reports.map((r) => r.availability_pct);
    const colors = reports.map((r) => {
      if (r.availability_pct >= 99) return "#34c38f";
      if (r.availability_pct >= 80) return "#e6a23c";
      return "#e05252";
    });

    const ctx = document.getElementById("availability-chart").getContext("2d");
    if (state.availabilityChart) state.availabilityChart.destroy();

    state.availabilityChart = new Chart(ctx, {
      type: "bar",
      data: {
        labels,
        datasets: [
          {
            label: "Availability (%)",
            data: values,
            backgroundColor: colors,
            borderRadius: 4,
          },
        ],
      },
      options: {
        indexAxis: "y",
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: {
            min: 0,
            max: 100,
            ticks: { color: "#8b94a3", callback: (v) => `${v}%` },
            grid: { color: "rgba(255,255,255,0.06)" },
          },
          y: {
            ticks: { color: "#eceff4" },
            grid: { display: false },
          },
        },
      },
    });
  }

  async function loadEvents() {
    const severity = document.getElementById("evt-severity-filter").value;
    const eventType = document.getElementById("evt-type-filter").value;
    const params = new URLSearchParams({ limit: "150" });
    if (severity) params.set("severity", severity);
    if (eventType) params.set("event_type", eventType);

    const resp = await apiFetch(`/api/events?${params.toString()}`);
    const container = document.getElementById("events-timeline");

    if (!resp.events.length) {
      container.innerHTML = '<div class="empty-state">No events match the current filter.</div>';
      return;
    }

    container.innerHTML = resp.events
      .map(
        (evt) => `
        <div class="timeline-item">
          <span class="badge ${escapeHtml(evt.severity)}">${escapeHtml(evt.severity)}</span>
          <div>
            <div>${escapeHtml(evt.message)}</div>
            <div class="list-row-sub mono">${escapeHtml(evt.event_type)}${
              evt.device_mac ? ` | ${escapeHtml(evt.device_mac)}` : ""
            }</div>
          </div>
          <span class="list-row-sub mono">${escapeHtml(formatTimestamp(evt.created_at))}</span>
        </div>
      `
      )
      .join("");
  }

  async function loadSettings() {
    const data = await apiFetch("/api/settings");
    document.getElementById("set-subnet").value = data.subnet;
    document.getElementById("set-discovery-interval").value = data.discovery_interval_seconds;
    document.getElementById("set-monitoring-interval").value = data.monitoring_interval_seconds;
    document.getElementById("set-offline-threshold").value = data.offline_threshold;
    document.getElementById("set-degraded-latency").value = data.degraded_latency_ms;
    document.getElementById("set-degraded-loss").value = data.degraded_packet_loss_pct;
  }

  async function refreshAll() {
    try {
      await Promise.all([loadHealth(), loadOverview(), loadDevices()]);
      if (state.activeView === "monitoring") {
        renderAvailabilityChart();
        await loadSelectedDeviceLatency();
      } else if (state.activeView === "events") {
        await loadEvents();
      }
      document.getElementById("last-updated").textContent =
        `Last synced: ${new Date().toLocaleTimeString()}`;
    } catch (err) {
      showToast(`Sync failed: ${err.message}`, "error");
    }
  }

  function setupAutoRefresh() {
    if (state.refreshTimer) clearInterval(state.refreshTimer);
    const enabled = document.getElementById("auto-refresh-toggle").checked;
    if (enabled) {
      state.refreshTimer = setInterval(refreshAll, 10000);
    }
  }

  function wireEvents() {
    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    });

    document.querySelectorAll("[data-jump]").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.jump));
    });

    document.getElementById("auto-refresh-toggle").addEventListener("change", setupAutoRefresh);

    document.getElementById("btn-run-scan").addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        const res = await apiFetch("/api/discovery/scan", {
          method: "POST",
          body: JSON.stringify({ resolve_hostnames: false }),
        });
        showToast(
          `Scan complete (${res.subnet}): ${res.devices_found} found (${res.new_devices} new)`
        );
        await refreshAll();
      } catch (err) {
        showToast(`Discovery failed: ${err.message}`, "error");
      } finally {
        btn.disabled = false;
      }
    });

    document.getElementById("btn-run-check").addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        const res = await apiFetch("/api/monitoring/check", { method: "POST" });
        showToast(
          `Health check complete: ${res.online_count} online, ${res.degraded_count} degraded, ${res.offline_count} offline`
        );
        await refreshAll();
      } catch (err) {
        showToast(`Monitoring check failed: ${err.message}`, "error");
      } finally {
        btn.disabled = false;
      }
    });

    document.getElementById("inv-search").addEventListener("input", () => loadDevices());
    document.getElementById("inv-status-filter").addEventListener("change", () => loadDevices());
    document.getElementById("inv-sort").addEventListener("change", renderInventoryTable);

    document.getElementById("inventory-tbody").addEventListener("click", async (e) => {
      const btn = e.target.closest("button[data-action]");
      if (!btn) return;
      const mac = btn.dataset.mac;
      const action = btn.dataset.action;

      if (action === "chart") {
        state.selectedDeviceMac = mac;
        switchView("monitoring");
        syncDeviceSelector();
        await loadSelectedDeviceLatency();
      } else if (action === "rename") {
        const device = state.devices.find((d) => d.mac_address === mac);
        if (!device) return;
        state.renameMac = mac;
        document.getElementById("rename-target-meta").textContent =
          `${device.ip_address} | ${device.mac_address}`;
        document.getElementById("rename-input").value = device.custom_name || "";
        document.getElementById("rename-dialog").showModal();
      } else if (action === "delete") {
        try {
          await apiFetch(`/api/devices/${encodeURIComponent(mac)}`, { method: "DELETE" });
          showToast(`Removed device ${mac}`);
          await refreshAll();
        } catch (err) {
          showToast(`Delete failed: ${err.message}`, "error");
        }
      }
    });

    document.getElementById("rename-cancel").addEventListener("click", () => {
      document.getElementById("rename-dialog").close();
    });

    document.getElementById("rename-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.renameMac) return;
      const newName = document.getElementById("rename-input").value.trim() || null;
      try {
        await apiFetch(`/api/devices/${encodeURIComponent(state.renameMac)}`, {
          method: "PATCH",
          body: JSON.stringify({ custom_name: newName }),
        });
        document.getElementById("rename-dialog").close();
        showToast("Device label saved.");
        await refreshAll();
      } catch (err) {
        showToast(`Rename failed: ${err.message}`, "error");
      }
    });

    document.getElementById("chart-device-select").addEventListener("change", (e) => {
      state.selectedDeviceMac = e.target.value;
      loadSelectedDeviceLatency();
    });

    document.getElementById("evt-severity-filter").addEventListener("change", loadEvents);
    document.getElementById("evt-type-filter").addEventListener("change", loadEvents);
    document.getElementById("btn-refresh-events").addEventListener("click", loadEvents);

    document.getElementById("btn-reload-settings").addEventListener("click", loadSettings);
    document.getElementById("settings-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const payload = {
        subnet: document.getElementById("set-subnet").value.trim(),
        discovery_interval_seconds: Number(
          document.getElementById("set-discovery-interval").value
        ),
        monitoring_interval_seconds: Number(
          document.getElementById("set-monitoring-interval").value
        ),
        offline_threshold: Number(document.getElementById("set-offline-threshold").value),
        degraded_latency_ms: Number(document.getElementById("set-degraded-latency").value),
        degraded_packet_loss_pct: Number(document.getElementById("set-degraded-loss").value),
      };
      try {
        await apiFetch("/api/settings", {
          method: "PUT",
          body: JSON.stringify(payload),
        });
        showToast("Settings updated and applied to runtime.");
      } catch (err) {
        showToast(`Invalid settings: ${err.message}`, "error");
      }
    });
  }

  document.addEventListener("DOMContentLoaded", async () => {
    wireEvents();
    await Promise.all([refreshAll(), loadSettings()]);
    setupAutoRefresh();
  });
})();

