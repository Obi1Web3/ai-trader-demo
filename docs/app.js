"use strict";

const dataRoots = ["data/public", "../data/public"];

async function loadFirst(filename, parse) {
  for (const root of dataRoots) {
    try {
      const response = await fetch(`${root}/${filename}`, { cache: "no-store" });
      if (response.ok) return parse(response);
    } catch (_error) {
      // Try the second relative path for local docs/ previews.
    }
  }
  throw new Error(`${filename} is not available`);
}

function money(value) {
  if (value === null || value === undefined || value === "") return "—";
  if (!Number.isFinite(Number(value))) return "—";
  return new Intl.NumberFormat(undefined, {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 2,
  }).format(Number(value));
}

function formatTime(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value || "Unknown time") : date.toLocaleString();
}

function drawEquity(history) {
  const canvas = document.querySelector("#equity-chart");
  const context = canvas.getContext("2d");
  const bounds = canvas.getBoundingClientRect();
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, Math.round(bounds.width * ratio));
  canvas.height = Math.max(1, Math.round(bounds.height * ratio));
  context.scale(ratio, ratio);

  const width = bounds.width;
  const height = bounds.height;
  const values = history.map((point) => Number(point.equity)).filter(Number.isFinite);
  if (values.length === 0) return false;

  const padding = 18;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  context.strokeStyle = "#d7e0e9";
  context.lineWidth = 1;
  context.beginPath();
  context.moveTo(padding, height - padding);
  context.lineTo(width - padding, height - padding);
  context.stroke();

  context.strokeStyle = "#1769aa";
  context.lineWidth = 2;
  context.beginPath();
  values.forEach((value, index) => {
    const x = padding + (index / Math.max(values.length - 1, 1)) * (width - padding * 2);
    const y = height - padding - ((value - min) / span) * (height - padding * 2);
    if (index === 0) context.moveTo(x, y);
    else context.lineTo(x, y);
  });
  context.stroke();
  return true;
}

function renderDecisions(rows) {
  const container = document.querySelector("#decisions");
  container.replaceChildren();
  const recent = rows.slice(-20).reverse();
  if (recent.length === 0) {
    container.textContent = "No decisions have been published yet.";
    return;
  }

  for (const row of recent) {
    const item = document.createElement("article");
    item.className = "decision";
    const heading = document.createElement("div");
    heading.className = "decision-head";
    const signal = row.signal?.side?.toUpperCase() || "NO SIGNAL";
    const status = row.order_result?.status || row.risk_result?.reason || "No order";
    const label = document.createElement("strong");
    label.textContent = `${signal} · ${status}`;
    const time = document.createElement("time");
    time.dateTime = String(row.time || "");
    time.textContent = formatTime(row.time);
    heading.append(label, time);

    const details = document.createElement("p");
    const reason = row.ai_verdict?.reason || "No AI verdict";
    details.textContent = `AI: ${reason} · PnL: ${money(row.pnl || 0)}`;
    item.append(heading, details);
    container.append(item);
  }
}

async function startDashboard() {
  const equityStatus = document.querySelector("#equity-status");
  try {
    const state = await loadFirst("state.json", (response) => response.json());
    const position = state.open_position;
    document.querySelector("#open-position").textContent = position
      ? `${String(position.side || "open").toUpperCase()} · ${position.quantity ?? "?"}`
      : "Flat";
    document.querySelector("#daily-pnl").textContent = money(state.daily_pnl || 0);
  } catch (_error) {
    document.querySelector("#open-position").textContent = "Unavailable";
    document.querySelector("#daily-pnl").textContent = "—";
  }

  try {
    const equity = await loadFirst("equity.json", (response) => response.json());
    const history = Array.isArray(equity.history) ? equity.history : [];
    if (!drawEquity(history)) equityStatus.textContent = "No equity history yet.";
    else equityStatus.textContent = `${history.length} recorded equity points.`;
    document.querySelector("#current-equity").textContent = money(equity.equity);
    document.querySelector("#updated-at").textContent = formatTime(equity.updated_at);
  } catch (_error) {
    equityStatus.textContent = "Public equity data is not available yet.";
  }

  try {
    const text = await loadFirst("decisions.jsonl", (response) => response.text());
    const rows = text.split(/\r?\n/).filter(Boolean).flatMap((line) => {
      try {
        return [JSON.parse(line)];
      } catch (_error) {
        return [];
      }
    });
    renderDecisions(rows);
  } catch (_error) {
    renderDecisions([]);
  }
}

window.addEventListener("resize", () => {
  loadFirst("equity.json", (response) => response.json())
    .then((equity) => drawEquity(Array.isArray(equity.history) ? equity.history : []))
    .catch(() => {});
});

startDashboard();
