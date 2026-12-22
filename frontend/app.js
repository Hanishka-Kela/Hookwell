"use strict";

const state = {
  activeView: "overview",
  events: { page: 1, pageSize: 20, pages: 0, total: 0, search: "", status: "" },
  ledger: { page: 1, pageSize: 12, pages: 0, total: 0 },
  searchTimer: null,
};

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];

function formatNumber(value) {
  return new Intl.NumberFormat("en-IN").format(value ?? 0);
}

function formatMoney(paise) {
  if (!Number.isInteger(paise)) return "—";
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" }).format(paise / 100);
}

function formatTime(value) {
  if (!value) return "—";
  return new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}

function statusChip(status) {
  const span = document.createElement("span");
  span.className = `status-chip ${status.toLowerCase()}`;
  span.textContent = status;
  return span;
}

function cell(text, title = "") {
  const td = document.createElement("td");
  td.textContent = text;
  if (title) td.title = title;
  return td;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const body = await response.json().catch(() => ({ detail: "Invalid server response" }));
  if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
  return body;
}

function showToast(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.hidden = false;
  window.clearTimeout(showToast.timer);
  showToast.timer = window.setTimeout(() => { toast.hidden = true; }, 3500);
}

function setHealth(healthy, detail) {
  const dot = $("#sidebar-health-dot");
  dot.classList.toggle("is-healthy", healthy);
  dot.classList.toggle("is-error", !healthy);
  $("#sidebar-health").textContent = healthy ? "System healthy" : "System unavailable";
  $("#sidebar-health-detail").textContent = detail;
}

async function loadOverview() {
  try {
    const data = await api("/api/dashboard/overview");
    const { total, processed, pending, dead } = data.events;
    const percentage = total ? (processed / total) * 100 : 0;
    $("#metric-total").textContent = formatNumber(total);
    $("#metric-processed").textContent = formatNumber(processed);
    $("#metric-pending").textContent = formatNumber(pending);
    $("#metric-dead").textContent = formatNumber(dead);
    $("#metric-ledger").textContent = formatNumber(data.ledger_transactions);
    $("#processed-rate").textContent = `${percentage.toFixed(1)}% of received events`;
    $("#processed-percent").textContent = `${percentage.toFixed(1)}% processed`;
    $("#remaining-count").textContent = `${formatNumber(pending + dead)} pending or dead`;
    $("#processed-bar").style.width = `${percentage}%`;
    $(".progress-track").setAttribute("aria-valuenow", String(Math.round(percentage)));
    $("#throughput-chip").textContent = dead ? "Attention needed" : "Operational";
    $("#throughput-chip").className = `status-chip ${dead ? "dead" : "processed"}`;
    for (const [selector, value] of [["#api-health", data.health.api], ["#database-health", data.health.database]]) {
      const element = $(selector);
      element.textContent = value;
      element.className = "health-value is-healthy";
    }
    setHealth(true, "API and database connected");
  } catch (error) {
    setHealth(false, error.message);
    for (const selector of ["#api-health", "#database-health"]) {
      const element = $(selector);
      element.textContent = "Unavailable";
      element.className = "health-value is-error";
    }
  }
}

function appendEventRow(body, event, detailed = false) {
  const row = document.createElement("tr");
  row.className = "clickable-row";
  row.tabIndex = 0;
  const idCell = document.createElement("td");
  const eventButton = document.createElement("button");
  eventButton.className = "event-link";
  eventButton.type = "button";
  eventButton.textContent = event.event_id;
  eventButton.title = event.event_id;
  idCell.append(eventButton);
  row.append(idCell, cell(event.event_type), cell(""));
  row.lastChild.append(statusChip(event.status));
  row.append(cell(formatMoney(event.amount)), cell(formatTime(event.received_at)));
  if (detailed) {
    row.append(cell(formatTime(event.processed_at)), cell(String(event.attempt_count)), cell(event.last_error || "—", event.last_error || ""));
  }
  const open = () => openEvent(event.id);
  row.addEventListener("click", open);
  row.addEventListener("keydown", (keyEvent) => { if (keyEvent.key === "Enter") open(); });
  body.append(row);
}

async function loadRecentEvents() {
  const status = $("#recent-state");
  try {
    const data = await api("/api/dashboard/events?page=1&page_size=5");
    const body = $("#recent-events-body");
    body.replaceChildren();
    if (!data.items.length) {
      status.textContent = "No webhook events have been received yet.";
      status.className = "table-state";
      status.hidden = false;
      $("#recent-table-wrap").hidden = true;
      return;
    }
    data.items.forEach((event) => appendEventRow(body, event));
    status.hidden = true;
    $("#recent-table-wrap").hidden = false;
  } catch (error) {
    status.textContent = `Could not load events: ${error.message}`;
    status.className = "table-state is-error";
    status.hidden = false;
    $("#recent-table-wrap").hidden = true;
  }
}

async function loadEvents() {
  const viewState = $("#events-state");
  viewState.textContent = "Loading events…";
  viewState.className = "table-state";
  viewState.hidden = false;
  $("#events-table-wrap").hidden = true;
  $("#events-pagination").hidden = true;
  const params = new URLSearchParams({ page: state.events.page, page_size: state.events.pageSize });
  if (state.events.search) params.set("search", state.events.search);
  if (state.events.status) params.set("status", state.events.status);
  try {
    const data = await api(`/api/dashboard/events?${params}`);
    Object.assign(state.events, data.pagination);
    const body = $("#events-body");
    body.replaceChildren();
    if (!data.items.length) {
      viewState.textContent = "No events match the current filters.";
      return;
    }
    data.items.forEach((event) => appendEventRow(body, event, true));
    viewState.hidden = true;
    $("#events-table-wrap").hidden = false;
    updatePagination("events");
  } catch (error) {
    viewState.textContent = `Could not load events: ${error.message}`;
    viewState.className = "table-state is-error";
  }
}

function updatePagination(kind) {
  const pageState = state[kind];
  const container = $(`#${kind}-pagination`);
  $(`#${kind}-page-summary`).textContent = `Page ${pageState.page} of ${pageState.pages} · ${formatNumber(pageState.total)} total`;
  $(`#${kind}-prev`).disabled = pageState.page <= 1;
  $(`#${kind}-next`).disabled = pageState.page >= pageState.pages;
  container.hidden = false;
}

async function openEvent(id) {
  const dialog = $("#event-dialog");
  $("#dialog-title").textContent = "Loading event…";
  $("#dialog-content").textContent = "Fetching event details…";
  if (!dialog.open) dialog.showModal();
  try {
    const event = await api(`/api/dashboard/events/${encodeURIComponent(id)}`);
    $("#dialog-title").textContent = event.event_id;
    const content = $("#dialog-content");
    content.replaceChildren();
    const grid = document.createElement("div");
    grid.className = "detail-grid";
    const details = [
      ["Status", event.status], ["Event type", event.event_type], ["Amount", formatMoney(event.amount)],
      ["Provider", event.provider], ["Payment ID", event.provider_payment_id || "—"], ["Retry attempts", String(event.attempt_count)],
      ["Received", formatTime(event.received_at)], ["Processed", formatTime(event.processed_at)],
      ["Next attempt", formatTime(event.next_attempt_at)], ["Last error", event.last_error || "—"],
    ];
    for (const [label, value] of details) {
      const item = document.createElement("div"); item.className = "detail-item";
      const caption = document.createElement("span"); caption.textContent = label;
      const strong = document.createElement("strong"); strong.textContent = value;
      item.append(caption, strong); grid.append(item);
    }
    const title = document.createElement("h3"); title.className = "payload-title"; title.textContent = "Raw JSON payload";
    const pre = document.createElement("pre"); pre.textContent = JSON.stringify(event.raw_payload, null, 2);
    content.append(grid, title, pre);
  } catch (error) {
    $("#dialog-content").textContent = `Could not load event: ${error.message}`;
  }
}

function accountName(value) {
  return value.split("_").map((word) => word[0].toUpperCase() + word.slice(1)).join(" ");
}

async function loadLedger() {
  const viewState = $("#ledger-state");
  viewState.textContent = "Loading ledger transactions…";
  viewState.className = "table-state panel";
  viewState.hidden = false;
  $("#ledger-list").hidden = true;
  $("#ledger-pagination").hidden = true;
  try {
    const data = await api(`/api/dashboard/ledger?page=${state.ledger.page}&page_size=${state.ledger.pageSize}`);
    Object.assign(state.ledger, data.pagination);
    const list = $("#ledger-list"); list.replaceChildren();
    if (!data.items.length) { viewState.textContent = "No ledger transactions have been posted yet."; return; }
    for (const transaction of data.items) {
      const article = document.createElement("article"); article.className = "panel ledger-transaction";
      const heading = document.createElement("div"); heading.className = "transaction-heading";
      const headingText = document.createElement("div");
      const title = document.createElement("h2"); title.textContent = transaction.event_type;
      const id = document.createElement("p"); id.textContent = transaction.event_id;
      headingText.append(title, id);
      const time = document.createElement("span"); time.className = "transaction-time"; time.textContent = formatTime(transaction.created_at);
      heading.append(headingText, time);
      const entries = document.createElement("div"); entries.className = "ledger-entries";
      for (const entry of transaction.entries) {
        const item = document.createElement("div"); item.className = "ledger-entry";
        const mark = document.createElement("span"); mark.className = `direction-mark ${entry.direction.toLowerCase()}`; mark.textContent = entry.direction === "DEBIT" ? "DR" : "CR";
        const account = document.createElement("div"); account.className = "entry-account";
        const accountTitle = document.createElement("strong"); accountTitle.textContent = accountName(entry.account);
        const direction = document.createElement("span"); direction.textContent = entry.direction;
        account.append(accountTitle, direction);
        const amount = document.createElement("span"); amount.className = "entry-amount"; amount.textContent = formatMoney(entry.amount);
        item.append(mark, account, amount); entries.append(item);
      }
      article.append(heading, entries); list.append(article);
    }
    viewState.hidden = true; list.hidden = false; updatePagination("ledger");
  } catch (error) {
    viewState.textContent = `Could not load ledger: ${error.message}`;
    viewState.className = "table-state panel is-error";
  }
}

function switchView(name) {
  state.activeView = name;
  $$(".view").forEach((view) => view.classList.toggle("is-active", view.id === `view-${name}`));
  $$(".nav-item").forEach((item) => item.classList.toggle("is-active", item.dataset.view === name));
  $(".sidebar").classList.remove("is-open");
  $("#mobile-menu").setAttribute("aria-expanded", "false");
  if (name === "events") loadEvents();
  if (name === "ledger") loadLedger();
  window.scrollTo({ top: 0 });
}

async function submitSimulator(event) {
  event.preventDefault();
  const button = $("#simulator-submit");
  const amountInRupees = Number($("#simulator-amount").value);
  const amount = Math.round(amountInRupees * 100);
  if (!Number.isFinite(amountInRupees) || amountInRupees <= 0 || !Number.isSafeInteger(amount)) {
    showToast("Enter a valid positive INR amount with at most two decimal places."); return;
  }
  button.disabled = true; button.textContent = "Sending…";
  $("#response-status").textContent = "Sending"; $("#response-status").className = "status-chip pending";
  try {
    const data = await api("/api/simulator/deliveries", { method: "POST", body: JSON.stringify({ event_type: $("#simulator-type").value, amount, duplicate: $("#simulator-duplicate").checked }) });
    $("#simulator-response").textContent = JSON.stringify(data, null, 2);
    const succeeded = data.responses.every((response) => response.status_code === 200);
    $("#response-status").textContent = succeeded ? "Delivered" : "Failed";
    $("#response-status").className = `status-chip ${succeeded ? "processed" : "dead"}`;
    showToast(`Webhook ${data.event_id} delivered.`);
    await Promise.all([loadOverview(), loadRecentEvents()]);
  } catch (error) {
    $("#simulator-response").textContent = JSON.stringify({ error: error.message }, null, 2);
    $("#response-status").textContent = "Unavailable"; $("#response-status").className = "status-chip dead";
  } finally { button.disabled = false; button.textContent = "Send test webhook"; }
}

function bindEvents() {
  $$(".nav-item").forEach((button) => button.addEventListener("click", () => switchView(button.dataset.view)));
  $$('[data-go-to]').forEach((button) => button.addEventListener("click", () => switchView(button.dataset.goTo)));
  $("#mobile-menu").addEventListener("click", () => {
    const open = $(".sidebar").classList.toggle("is-open");
    $("#mobile-menu").setAttribute("aria-expanded", String(open));
  });
  $("#event-search").addEventListener("input", (event) => {
    window.clearTimeout(state.searchTimer);
    state.searchTimer = window.setTimeout(() => { state.events.search = event.target.value.trim(); state.events.page = 1; loadEvents(); }, 300);
  });
  $("#event-status").addEventListener("change", (event) => { state.events.status = event.target.value; state.events.page = 1; loadEvents(); });
  $("#event-refresh").addEventListener("click", loadEvents);
  $("#ledger-refresh").addEventListener("click", loadLedger);
  for (const kind of ["events", "ledger"]) {
    $(`#${kind}-prev`).addEventListener("click", () => { state[kind].page -= 1; kind === "events" ? loadEvents() : loadLedger(); });
    $(`#${kind}-next`).addEventListener("click", () => { state[kind].page += 1; kind === "events" ? loadEvents() : loadLedger(); });
  }
  $("#dialog-close").addEventListener("click", () => $("#event-dialog").close());
  $("#event-dialog").addEventListener("click", (event) => { if (event.target === $("#event-dialog")) $("#event-dialog").close(); });
  $("#simulator-form").addEventListener("submit", submitSimulator);
}

bindEvents();
loadOverview();
loadRecentEvents();
window.setInterval(() => {
  loadOverview();
  if (state.activeView === "overview") loadRecentEvents();
}, 3000);
