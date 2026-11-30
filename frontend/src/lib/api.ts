import { authHeaders, withAuthTicket } from "@/lib/apiAuth";
import type { DeskMe, DeskPrefs } from "@/lib/deskPrefs";

const BASE = "";

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export const AUTH_REQUIRED_MESSAGE =
  "This server needs your key. Paste it in the \"Connect to your server\" box at the top of the page.";

export function isAuthRequiredError(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 401 || error.status === 403);
}

export interface CorrelationResponse {
  labels: string[];
  matrix: number[][];
}

async function errorFromResponse(res: Response): Promise<ApiError> {
  let detail = `HTTP ${res.status}`;
  try {
    const body = await res.json();
    detail = body.detail || body.message || detail;
  } catch { /* ignore */ }
  if (res.status === 401 || res.status === 403) {
    detail = AUTH_REQUIRED_MESSAGE;
  }
  return new ApiError(detail, res.status);
}

export async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const { headers, ...rest } = options ?? {};
  const mergedHeaders: Record<string, string> = { "Content-Type": "application/json", ...authHeaders() };
  if (headers) {
    new Headers(headers).forEach((value, key) => {
      mergedHeaders[key] = value;
    });
  }
  const res = await fetch(`${BASE}${path}`, {
    ...rest,
    headers: mergedHeaders,
  });
  if (!res.ok) {
    throw await errorFromResponse(res);
  }
  const text = await res.text();
  if (!text) return {} as T;

  const contentType = res.headers.get("content-type") || "";
  if (!contentType.includes("application/json")) {
    const preview = text.slice(0, 80).replace(/\s+/g, " ");
    throw new ApiError(
      `Expected JSON from ${path}, got ${contentType || "unknown content type"}: ${preview}`,
      res.status,
    );
  }

  return JSON.parse(text) as T;
}

export interface UploadResult {
  status: string;
  file_path: string;
  filename: string;
}

export type BoardSide = "LONG" | "SHORT" | "STEER_CLEAR" | "NO_EDGE";

export interface BoardRow {
  symbol: string;
  name?: string;
  industry?: string;
  asset_class: string;
  as_of: string | null;
  side: BoardSide;
  score: number;
  votes: { trend: number; structure: number; momentum: number; forecast: number };
  reasons: string[];
  cautions: string[];
  price: number;
  change_percent: number | null;
  rsi: number | null;
  atr: number | null;
  kronos_change_pct: number | null;
  /** TradingAgents (Tauric) research view: an indicator only, never one of the four votes. */
  ta?: { verdict: "BUY" | "HOLD" | "SELL"; vote: number; confidence: number | null; reason: string; as_of: string; leak_suspect?: boolean } | null;
  entry: number | null;
  stop: number | null;
  target: number | null;
  risk_pct: number | null;
  short_note: string | null;
  stale: boolean;
  history: {
    side: HistoryStats | null;
    symbol_side: HistoryStats | null;
    symbol: Pick<HistoryStats, "trades" | "win_rate" | "avg_r"> | null;
  } | null;
}

export interface HistoryStats {
  trades: number;
  win_rate: number | null;
  avg_r: number | null;
  total_r: number;
  profit_factor: number | null;
}

export interface TrackRecord {
  closed_trades: number;
  win_rate: number | null;
  expectancy_r: number | null;
  sleeve_inr?: number;
  verdict: "untested" | "too_few_trades" | "positive" | "negative";
}

export interface PaperTrade {
  id: string;
  symbol: string;
  side: "LONG" | "SHORT";
  entry: number;
  stop: number;
  target: number;
  qty: number;
  risk_inr: number;
  opened_at: string;
  opened_bar: string | null;
  status: "OPEN" | "CLOSED";
  exit_price?: number;
  exit_reason?: "stop" | "target" | "time" | "trail" | "manual";
  exit_date?: string;
  r_multiple?: number;
  pnl_inr?: number;
  current_price?: number;
  price_as_of?: string | null;
  unrealized_inr?: number;
  closed_at?: string;
  bars_held?: number;
  atr?: number | null;
  plan?: ExitPlan;
  plans?: Array<{ plan: ExitPlan; from: string | null; set_at?: string }>;
  stop_now?: number;
  best_price?: number;
  locked_in_inr?: number;
  data_warning?: { date: string; change_pct: number } | null;
  stop_moves?: Array<{ price: number; from: string | null; set_at?: string }>;
  suggestion?: { action: "hold" | "trail" | "breakeven" | "exit"; text: string; stop?: number };
  review?: {
    best_move_r: number;
    worst_move_r: number;
    what_happened: string;
    lesson: string;
    if_exit_style: Record<ExitPlan, number | null>;
    best_style: ExitPlan | null;
  } | null;
  votes?: BoardRow["votes"] | null;
  decision?: {
    name?: string | null;
    industry?: string | null;
    score?: number | null;
    reasons?: string[];
    cautions?: string[];
    rsi?: number | null;
    atr?: number | null;
    kronos_change_pct?: number | null;
    risk_pct?: number | null;
    history?: HistoryStats | null;
    side_history?: HistoryStats | null;
  };
}

export interface BoardJob<T> {
  id: string;
  kind: "scan" | "replay";
  status: "running" | "done" | "failed";
  done: number;
  total: number;
  /** Scans run in two passes: "prices" (every stock, fast), then "forecast" (the AI forecast for the leaders). */
  phase?: "prices" | "forecast";
  result: T | null;
  error: string | null;
}

export type ExitPlan = "fixed" | "breakeven" | "trail" | "trail_run";

export interface PlanResult {
  overall: HistoryStats;
  long: HistoryStats;
  short: HistoryStats;
  exit_mix: Record<"target" | "stop" | "trail" | "time", number>;
}

export interface HistoryTest {
  plans?: Record<ExitPlan, PlanResult>;
  universe?: string;
  ran_at: string;
  period: string;
  rules: string;
  overall: HistoryStats;
  long: HistoryStats;
  short: HistoryStats;
  by_symbol?: Record<string, HistoryStats & { LONG: HistoryStats; SHORT: HistoryStats }>;
}

export interface SignalBoard {
  engine_id: string;
  universe?: string;
  include_funds?: boolean;
  scanned_at?: string;
  long: BoardRow[];
  short: BoardRow[];
  steer_clear: BoardRow[];
  no_edge: string[];
  rows: BoardRow[];
  scanned: number;
  failed: Array<{ symbol: string; error: string }>;
  kronos_live: boolean;
  /** Set when today's prices came from Kite (owner's desk, during the session). */
  live?: { source: "kite"; at: string } | null;
  as_of: string | null;
  method: string;
  track_record: TrackRecord;
  expected_session: string;
  stale: string[];
  history: HistoryTest | null;
  just_closed?: PaperTrade[];
}

export interface AnalysisPayload {
  symbol: string;
  ticker: string;
  current_price: number;
  change_percent: number;
  metrics: Record<string, unknown>;
  chart_data: Array<{
    time: string;
    open: number;
    high: number;
    low: number;
    close: number;
    volume?: number;
  }>;
}

export interface KronosForecastPayload {
  forecast_data: Array<{
    time: string;
    open: number;
    high: number;
    low: number;
    close: number;
  }>;
  kronos_projection: {
    expected_change_percent: number;
    projected_high: number;
    projected_low: number;
    trajectory_bias: string;
    model: string;
  };
  historical_data?: AnalysisPayload["chart_data"];
}

async function uploadFile(file: File): Promise<UploadResult> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${BASE}/upload`, { method: "POST", headers: authHeaders(), body: form });
  if (!res.ok) {
    throw await errorFromResponse(res);
  }
  return res.json();
}

function appendQueryParam(url: string, key: string, value: string): string {
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}${encodeURIComponent(key)}=${encodeURIComponent(value)}`;
}

export type StrategyRankInfo = {
  id: string;
  name: string;
  status: "paper" | "paper_switch" | "paper_watch" | string;
  pf: Record<string, number>;
  trades: Record<string, number>;
  verdict?: string;
  how?: string;
  weak_spot?: string;
};

export type StrategyRankIdea = {
  symbol: string;
  name: string;
  industry: string;
  close: number;
  score: number;
  signal: "Buy idea" | "Setting up";
  reason: string;
  entry_type?: "limit" | "next open";
  entry?: number;
  stop?: number;
  risk_per_share?: number;
  target_2r?: number;
};

export type StrategyRankResult = {
  strategy: string;
  name: string;
  status: string;
  as_of: string | null;
  universe: string;
  scanned: number;
  method: string;
  research: { how?: string; pf?: Record<string, number>; trades?: Record<string, number>; extra?: Record<string, string>; verdict?: string; weak_spot?: string };
  market: { nifty_up: boolean; breadth: number; benchmark: string };
  ideas: StrategyRankIdea[];
  counts: { buy: number; setting_up: number };
};

export const api = {
  uploadFile,
  intradayDays: (limit = 120) =>
    request<{ ok: boolean; data: import("@/lib/intraday").DayRow[] }>(`/api/desk/intraday/days?limit=${limit}`),
  intradaySearch: (query: string) =>
    request<{ ok: boolean; data: import("@/lib/intraday").SearchResult }>(`/api/desk/intraday/search${query ? `?${query}` : ""}`),
  intradayDay: (date: string) =>
    request<{ ok: boolean; data: import("@/lib/intraday").DayRecord | null; running: string | null }>(
      `/api/desk/intraday/day/${encodeURIComponent(date)}`,
    ),
  intradayRun: (date: string, kind: import("@/lib/intraday").RunKind) =>
    request<{ ok: boolean; started: string; date: string }>(
      `/api/desk/intraday/day/${encodeURIComponent(date)}/run?kind=${kind}`,
      { method: "POST" },
    ),
  intradayBackfill: (days = 30, force = false) =>
    request<{ ok: boolean; started: string; days: number }>(`/api/desk/intraday/backfill?days=${days}${force ? "&force=true" : ""}`, { method: "POST" }),
  intradayStats: () => request<{ ok: boolean; data: import("@/lib/intraday").IntradayStats }>("/api/desk/intraday/stats"),
  intradaySettings: () =>
    request<{ ok: boolean; data: import("@/lib/intraday").IntradaySettings; universes: Record<string, string> }>(
      "/api/desk/intraday/settings",
    ),
  intradaySaveSettings: (body: Partial<import("@/lib/intraday").IntradaySettings>) =>
    request<{ ok: boolean; data: import("@/lib/intraday").IntradaySettings }>("/api/desk/intraday/settings", {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  intradaySchedule: () =>
    request<{ ok: boolean; data: import("@/lib/intraday").ScheduleStatus }>("/api/desk/intraday/schedule"),
  btstToday: () =>
    request<{ ok: boolean; data: import("@/lib/btst").BtstRecord | null; schedule: import("@/lib/btst").BtstSchedule; job: import("@/lib/btst").BtstJob | null; store_last: string | null }>(
      "/api/desk/btst/today",
    ),
  btstDay: (date: string, kind: "live" | "replay" = "live") =>
    request<{ ok: boolean; data: import("@/lib/btst").BtstRecord | null }>(`/api/desk/btst/day/${encodeURIComponent(date)}?kind=${kind}`),
  btstDays: (kind: "live" | "replay" = "live", limit = 120) =>
    request<{ ok: boolean; data: import("@/lib/btst").BtstDayRow[] }>(`/api/desk/btst/days?kind=${kind}&limit=${limit}`),
  btstStats: () =>
    request<{ ok: boolean; data: { live: import("@/lib/btst").BtstStats; replay: import("@/lib/btst").BtstStats } }>("/api/desk/btst/stats"),
  btstJob: () => request<{ ok: boolean; data: import("@/lib/btst").BtstJob | null }>("/api/desk/btst/job"),
  btstScan: () => request<{ ok: boolean; started: string }>("/api/desk/btst/scan", { method: "POST" }),
  btstSettle: (date: string) =>
    request<{ ok: boolean; data: import("@/lib/btst").BtstRecord }>(`/api/desk/btst/settle?day=${encodeURIComponent(date)}`, { method: "POST" }),
  btstReplay: (years = 3) => request<{ ok: boolean; started: string; from: string; to: string }>(`/api/desk/btst/replay?years=${years}`, { method: "POST" }),
  getAlphadeskAnalysis: (symbol: string, period = "6mo", interval = "1d") =>
    request<{ ok: boolean; data: AnalysisPayload }>(
      `/api/analysis/${encodeURIComponent(symbol)}?period=${encodeURIComponent(period)}&interval=${encodeURIComponent(interval)}`,
    ),
  getKronosForecast: (symbol: string, lookback = 400, predLen = 15, fresh = false) =>
    request<{ ok: boolean; data: KronosForecastPayload }>(
      `/api/kronos/forecast/${encodeURIComponent(symbol)}?lookback=${lookback}&pred_len=${predLen}${fresh ? "&bypass_cache=true" : ""}`,
    ),
  saveDeskSignal: (
    symbol: string,
    planOrRaw: Record<string, unknown> | string,
    extras?: Record<string, unknown>,
    opts?: {
      fallback_heuristic?: boolean;
      analysis?: Record<string, unknown>;
      kronos?: Record<string, unknown>;
    },
  ) =>
    request<{ ok: boolean; signal_id: string; plan: Record<string, unknown> }>("/api/desk/signal", {
      method: "POST",
      body: JSON.stringify(
        typeof planOrRaw === "string"
          ? {
              symbol,
              raw: planOrRaw,
              extras,
              fallback_heuristic: opts?.fallback_heuristic ?? false,
              analysis: opts?.analysis,
              kronos: opts?.kronos,
            }
          : { symbol, plan: planOrRaw, extras },
      ),
    }),
  placeDeskPaperOrder: (body: {
    symbol: string;
    side: "buy" | "sell";
    quantity: number;
    signal_id?: string;
    profile_id?: string;
    record_close?: boolean;
    r_multiple?: number;
    pnl_inr?: number;
    engine_id?: string;
    close_outcome?: {
      r_multiple?: number;
      pnl_inr?: number;
      engine_id?: string;
    };
  }) =>
    request<{
      ok: boolean;
      profile_id: string;
      result: unknown;
      outcome?: { path: string; engine: Record<string, unknown> } | null;
    }>("/api/desk/paper-order", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getDeskLiveStatus: (broker = "dhan") =>
    request<{
      ok: boolean;
      data: Record<string, unknown>;
      sync: Record<string, unknown> | null;
      tickets: Array<Record<string, unknown>>;
    }>(`/api/desk/live/status?broker=${encodeURIComponent(broker)}`),
  postDeskLiveUnlock: (body: {
    engine_id: string;
    action?: "grant" | "revoke";
    approved_by?: string;
  }) =>
    request<{ ok: boolean; unlock: Record<string, unknown> }>("/api/desk/live/unlock", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  postDeskSignalApprove: (signalId: string, approved_by = "operator") =>
    request<{ ok: boolean; signal: Record<string, unknown> }>(
      `/api/desk/signal/${encodeURIComponent(signalId)}/approve`,
      { method: "POST", body: JSON.stringify({ approved_by }) },
    ),
  postDeskLiveSync: (profile_id?: string) =>
    request<{ ok: boolean; data: Record<string, unknown> }>("/api/desk/live/sync", {
      method: "POST",
      body: JSON.stringify(profile_id ? { profile_id } : {}),
    }),
  postDeskLiveTicket: (body: {
    signal_id: string;
    engine_id?: string;
    symbol?: string;
    side?: "buy" | "sell";
    quantity?: number;
    notional_inr?: number;
    order_type?: string;
    limit_price?: number;
    product?: string;
    broker?: string;
    notes?: string;
  }) =>
    request<{ ok: boolean; ticket: Record<string, unknown> }>("/api/desk/live/ticket", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  postDeskLiveTicketFill: (
    ticketId: string,
    body?: {
      fill_price?: number;
      fill_qty?: number;
      broker_order_id?: string;
      notes?: string;
    },
  ) =>
    request<{ ok: boolean; ticket: Record<string, unknown> }>(
      `/api/desk/live/ticket/${encodeURIComponent(ticketId)}/fill`,
      { method: "POST", body: JSON.stringify(body ?? {}) },
    ),
  postDeskReplayBrPdhPdl: (body?: {
    symbol?: string;
    period?: string;
    max_trades?: number;
    risk_inr?: number;
    skip_if_n_ge?: number;
  }) =>
    request<{ ok: boolean; data: Record<string, unknown> }>("/api/desk/live/replay-br-pdh-pdl", {
      method: "POST",
      body: JSON.stringify(body ?? {}),
    }),
  postDeskMorning: (body?: { target_net?: number; force?: boolean }) =>
    request<{ ok: boolean; data: Record<string, unknown> }>("/api/desk/morning", {
      method: "POST",
      body: JSON.stringify(body ?? {}),
    }),
  getDeskTaxYtd: (fy?: string) =>
    request<{ ok: boolean; data: Record<string, unknown> }>(
      `/api/desk/tax-ytd${fy ? `?fy=${encodeURIComponent(fy)}` : ""}`,
    ),
  getDeskTokenBudget: () =>
    request<{ ok: boolean; data: Record<string, unknown> }>("/api/desk/token-budget"),
  postDeskAuditExport: (as_zip = true) =>
    request<{ ok: boolean; data: Record<string, unknown> }>("/api/desk/audit/export", {
      method: "POST",
      body: JSON.stringify({ as_zip }),
    }),
  saveDeskPortfolio: (holdings: Record<string, unknown>[]) =>
    request<{ ok: boolean; count: number }>("/api/desk/portfolio", {
      method: "POST",
      body: JSON.stringify({ holdings }),
    }),
  getDeskPortfolio: () =>
    request<{ ok: boolean; data: unknown }>("/api/desk/portfolio"),
  deskSellLadder: (target_net: number, holdings?: Record<string, unknown>[]) =>
    request<{ ok: boolean; raised_net: number; orders: unknown[] }>("/api/desk/sell-ladder", {
      method: "POST",
      body: JSON.stringify({ target_net, holdings }),
    }),
  getDeskScorecard: () =>
    request<{
      ok: boolean
      engines: Array<Record<string, unknown>>
      recent_outcomes: Array<Record<string, unknown>>
    }>("/api/desk/scorecard"),
  getDeskSurvival: () =>
    request<{ ok: boolean; data: Record<string, unknown> }>("/api/desk/survival"),
  postDeskHeartbeat: () =>
    request<{ ok: boolean; data: Record<string, unknown> }>("/api/desk/survival/heartbeat", {
      method: "POST",
      body: "{}",
    }),
  postPmPlan: (body: {
    target_net?: number;
    max_names?: number;
    holdings?: Record<string, unknown>[];
    symbols?: string[];
    full_universe?: boolean;
    include_etfs?: boolean;
  }) =>
    request<{ ok: boolean; plan: Record<string, unknown> }>("/api/desk/pm/plan", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  postDeskBoard: (body: { symbols?: string[]; with_kronos?: boolean } = {}) =>
    request<{ ok: boolean; data: SignalBoard }>("/api/desk/board", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getBoardPaper: () =>
    request<{ ok: boolean; trades: PaperTrade[]; track_record: TrackRecord }>(
      "/api/desk/board/paper",
    ),
  postBoardPaper: (body: {
    symbol: string;
    risk_inr: number;
    name?: string;
    industry?: string;
    universe?: string;
    plan?: ExitPlan;
  }) =>
    request<{ ok: boolean; trade: PaperTrade }>("/api/desk/board/paper", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  postBoardPlan: (tradeId: string, plan: ExitPlan) =>
    request<{ ok: boolean; trade: PaperTrade }>(
      `/api/desk/board/paper/${encodeURIComponent(tradeId)}/plan`,
      { method: "POST", body: JSON.stringify({ plan }) },
    ),
  postBoardStop: (tradeId: string, price: number) =>
    request<{ ok: boolean; trade: PaperTrade }>(
      `/api/desk/board/paper/${encodeURIComponent(tradeId)}/stop`,
      { method: "POST", body: JSON.stringify({ price }) },
    ),
  postBoardExit: (tradeId: string) =>
    request<{ ok: boolean; trade: PaperTrade; track_record: TrackRecord }>(
      `/api/desk/board/paper/${encodeURIComponent(tradeId)}/exit`,
      { method: "POST", body: "{}" },
    ),
  postBoardSettle: () =>
    request<{ ok: boolean; closed: PaperTrade[]; track_record: TrackRecord }>(
      "/api/desk/board/settle",
      { method: "POST", body: "{}" },
    ),
  getMe: () => request<{ ok: boolean; data: DeskMe }>("/api/desk/me"),
  putMyPrefs: (prefs: DeskPrefs) =>
    request<{ ok: boolean; data: DeskPrefs }>("/api/desk/me/prefs", { method: "PUT", body: JSON.stringify(prefs) }),
  getUniverses: () =>
    request<{ ok: boolean; data: Array<{ key: string; label: string }> }>("/api/desk/universes"),
  postBoardScan: (body: { universe: string; include_funds: boolean }) =>
    request<{ ok: boolean; job_id: string }>("/api/desk/board/scan", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getBoardJob: <T,>(jobId: string) =>
    request<{ ok: boolean; job: BoardJob<T> }>(`/api/desk/board/jobs/${encodeURIComponent(jobId)}`),
  getStrategyRankCatalog: () =>
    request<{ ok: boolean; data: { strategies: StrategyRankInfo[]; method: string } }>("/api/desk/strategy-rank/catalog"),
  getStrategyRank: (strategy: string, universe: string) =>
    request<{ ok: boolean; data: StrategyRankResult }>(
      `/api/desk/strategy-rank?strategy=${encodeURIComponent(strategy)}&universe=${encodeURIComponent(universe)}`,
    ),
  getBoardLast: (universe: string) =>
    request<{ ok: boolean; data: SignalBoard | null }>(
      `/api/desk/board/last?universe=${encodeURIComponent(universe)}`,
    ),
  getBoardReplay: (universe = "core") =>
    request<{ ok: boolean; data: HistoryTest | null }>(
      `/api/desk/board/replay?universe=${encodeURIComponent(universe)}`,
    ),
  postBoardReplay: (universe = "core") =>
    request<{ ok: boolean; job_id: string }>("/api/desk/board/replay", {
      method: "POST",
      body: JSON.stringify({ universe }),
    }),
  postDeskQuickSignal: (body: {
    symbol: string;
    analysis?: Record<string, unknown>;
    kronos?: Record<string, unknown>;
    persist?: boolean;
  }) =>
    request<{ ok: boolean; signal_id?: string; plan: Record<string, unknown> }>(
      "/api/desk/quick-signal",
      { method: "POST", body: JSON.stringify(body) },
    ),
    postDeskArena: (body: {
    symbol: string
    target_net?: number
    analysis?: Record<string, unknown>
    kronos?: Record<string, unknown>
    debate_raw?: string
    include_break_retest?: boolean
  }) =>
    request<{
      ok: boolean
      signal_id: string
      plan: Record<string, unknown>
      votes: Array<Record<string, unknown>>
      levels?: Array<Record<string, unknown>>
      gates?: Record<string, unknown>
    }>("/api/desk/arena", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getBreakRetest: (symbol: string) =>
    request<{ ok: boolean; data: Record<string, unknown> }>(
      `/api/desk/break-retest/${encodeURIComponent(symbol)}`,
    ),
  postDeskOutcome: (body: {
    signal_id: string
    engine_id?: string
    r_multiple: number
    pnl_inr: number
    notes?: string
  }) =>
    request<{ ok: boolean; engine: Record<string, unknown> }>("/api/desk/outcome", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getCorrelation: (codes: string, days: number, method: "pearson" | "spearman") =>
    request<CorrelationResponse>(
      `/correlation?codes=${encodeURIComponent(codes)}&days=${encodeURIComponent(String(days))}&method=${encodeURIComponent(method)}`,
    ),
  listRuns: (limit?: number) => request<RunListItem[]>(`/runs${limit ? `?limit=${encodeURIComponent(String(limit))}` : ""}`),
  getRun: (id: string, params: RunDetailParams = {}) => {
    const q = new URLSearchParams();
    if (params.chart_payload) q.set("chart_payload", params.chart_payload);
    if (params.chart_symbol) q.set("chart_symbol", params.chart_symbol);
    const qs = q.toString();
    return request<RunData>(`/runs/${id}${qs ? `?${qs}` : ""}`);
  },
  getRunCode: (id: string) => request<Record<string, string>>(`/runs/${id}/code`),
  getRunPine: (id: string) => request<PineScriptResult>(`/runs/${id}/pine`),
  listSessions: () => request<SessionItem[]>("/sessions"),
  createSession: (title?: string) => request<SessionItem>("/sessions", { method: "POST", body: JSON.stringify({ title: title || "" }) }),
  deleteSession: (sid: string) => request<{ status: string }>(`/sessions/${sid}`, { method: "DELETE" }),
  renameSession: (sid: string, title: string) => request<{ status: string }>(`/sessions/${sid}`, { method: "PATCH", body: JSON.stringify({ title }) }),
  sendMessage: (sid: string, content: string) => request<{ message_id: string; attempt_id: string }>(`/sessions/${sid}/messages`, { method: "POST", body: JSON.stringify({ content }) }),
  cancelSession: (sid: string) => request<{ status: string }>(`/sessions/${sid}/cancel`, { method: "POST" }),
  getSessionMessages: (sid: string) => request<MessageItem[]>(`/sessions/${sid}/messages`),
  createGoal: (sid: string, body: CreateGoalRequest) =>
    request<GoalSnapshot>(`/sessions/${sid}/goal`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getGoal: (sid: string) => request<GoalSnapshot>(`/sessions/${sid}/goal`),
  updateGoal: (sid: string, body: UpdateGoalRequest) =>
    request<UpdateGoalResponse>(`/sessions/${sid}/goal`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  addGoalEvidence: (sid: string, body: AddGoalEvidenceRequest) =>
    request<AddGoalEvidenceResponse>(`/sessions/${sid}/goal/evidence`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateGoalStatus: (sid: string, body: UpdateGoalStatusRequest) =>
    request<UpdateGoalStatusResponse>(`/sessions/${sid}/goal/status`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  // Returns the bare stream URL (no auth in the query string). The SSE ticket
  // is minted per connect/reconnect inside useSSE (tickets are single-use, so
  // baking one into a cached URL would break reconnection).
  sseUrl: (sid: string, options?: { replay?: "active" }) => {
    let url = `${BASE}/sessions/${sid}/events`;
    if (options?.replay) url = appendQueryParam(url, "replay", options.replay);
    return url;
  },

  // Swarm API
  listSwarmPresets: () => request<SwarmPreset[]>("/swarm/presets"),
  createSwarmRun: (preset_name: string, user_vars: Record<string, string>) =>
    request<{ id: string; status: string }>("/swarm/runs", {
      method: "POST",
      body: JSON.stringify({ preset_name, user_vars }),
    }),
  listSwarmRuns: () => request<SwarmRunSummary[]>("/swarm/runs"),
  getSwarmRun: (id: string) => request<Record<string, unknown>>(`/swarm/runs/${id}`),
  swarmSseUrl: (id: string) => withAuthTicket(`${BASE}/swarm/runs/${id}/events`),
  cancelSwarmRun: (id: string) =>
    request<{ status: string }>(`/swarm/runs/${id}/cancel`, { method: "POST" }),
  retrySwarmRun: (id: string) =>
    request<{ id: string; status: string; preset_name: string }>(`/swarm/runs/${id}/retry`, { method: "POST" }),
  getLLMSettings: () => request<LLMSettings>("/settings/llm"),
  updateLLMSettings: (settings: UpdateLLMSettingsRequest) =>
    request<LLMSettings>("/settings/llm", {
      method: "PUT",
      body: JSON.stringify(settings),
    }),
  getDataSourceSettings: () => request<DataSourceSettings>("/settings/data-sources"),
  updateDataSourceSettings: (settings: UpdateDataSourceSettingsRequest) =>
    request<DataSourceSettings>("/settings/data-sources", {
      method: "PUT",
      body: JSON.stringify(settings),
    }),
  getChannelStatus: () => request<ChannelRuntimeStatus>("/channels/status"),
  startChannels: () => request<ChannelRuntimeActionResponse>("/channels/start", { method: "POST" }),
  stopChannels: () => request<ChannelRuntimeActionResponse>("/channels/stop", { method: "POST" }),
  runChannelPairingCommand: (body: ChannelPairingCommandRequest) =>
    request<ChannelPairingCommandResponse>("/channels/pairing/command", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // Alpha Zoo API
  listAlphas: (params: AlphaListParams = {}) => {
    const q = new URLSearchParams();
    if (params.zoo) q.set("zoo", params.zoo);
    if (params.theme) q.set("theme", params.theme);
    if (params.universe) q.set("universe", params.universe);
    if (params.limit !== undefined) q.set("limit", String(params.limit));
    const qs = q.toString();
    return request<AlphaListResponse>(`/alpha/list${qs ? `?${qs}` : ""}`);
  },
  getAlpha: (alphaId: string) =>
    request<AlphaDetailResponse>(`/alpha/${encodeURIComponent(alphaId)}`),
  createAlphaBench: (body: AlphaBenchRequest) =>
    request<{ status: string; job_id: string }>("/alpha/bench", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  alphaBenchStreamUrl: (jobId: string) =>
    withAuthTicket(`${BASE}/alpha/bench/${encodeURIComponent(jobId)}/stream`),
  createAlphaCompare: (body: AlphaCompareRequest) =>
    request<{ status: string; job_id: string }>("/alpha/compare", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  alphaCompareStreamUrl: (jobId: string) =>
    withAuthTicket(`${BASE}/alpha/compare/${encodeURIComponent(jobId)}/stream`),

  // Connector runtime channel — privileged surface actions (NOT agent tools).
  // commit is the ONLY action that writes a mandate; halt trips the kill switch.
  commitMandate: (body: CommitMandateRequest) =>
    request<CommitMandateResponse>("/mandate/commit", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  haltLive: (session_id?: string, broker?: string, reason?: string) =>
    request<HaltLiveResponse>("/live/halt", {
      method: "POST",
      body: JSON.stringify({ session_id, broker, reason }),
    }),
  // Read the persistent runtime status across all authorized brokers (SPEC §7.5).
  // Polled by the RunnerStatus panel; a plain authenticated GET, never a chat message.
  getLiveStatus: (signal?: AbortSignal) => request<LiveStatus>("/live/status", { signal }),
  verifyConnector: (profileId: string) =>
    request<ConnectorVerifyResponse>(`/live/connectors/${encodeURIComponent(profileId)}/verify?force=true`, {
      method: "POST",
    }),
  authorizeLive: (broker: string) =>
    request<LiveAuthorizeResponse>("/live/authorize", {
      method: "POST",
      body: JSON.stringify({ broker }),
    }),
  // Start/stop the persistent runner (SPEC §7.5). Privileged surface actions, not agent tools.
  startLiveRunner: (broker: string) =>
    request<LiveRunnerResponse>("/live/runner/start", {
      method: "POST",
      body: JSON.stringify({ broker }),
    }),
  stopLiveRunner: (broker: string) =>
    request<LiveRunnerResponse>("/live/runner/stop", {
      method: "POST",
      body: JSON.stringify({ broker }),
    }),
};

// --- Swarm types ---

export interface SwarmPreset {
  name: string;
  title: string;
  description: string;
  agent_count: number;
  variables: { name: string; description: string; required: boolean }[];
}

export interface SwarmRunSummary {
  id: string;
  preset_name: string;
  status: string;
  created_at: string;
  task_count: number;
  completed_count: number;
}

export interface LLMProviderOption {
  name: string;
  label: string;
  api_key_env?: string | null;
  base_url_env: string;
  default_model: string;
  default_base_url: string;
  api_key_required: boolean;
  auth_type?: string;
  login_command?: string | null;
}

export interface LLMSettings {
  provider: string;
  model_name: string;
  base_url: string;
  api_key_env?: string | null;
  api_key_configured: boolean;
  api_key_hint?: string | null;
  api_key_required: boolean;
  temperature: number;
  timeout_seconds: number;
  max_retries: number;
  reasoning_effort: string;
  sse_timeout_seconds: number;
  env_path: string;
  providers: LLMProviderOption[];
}

export interface UpdateLLMSettingsRequest {
  provider: string;
  model_name: string;
  base_url: string;
  api_key?: string;
  clear_api_key?: boolean;
  temperature: number;
  timeout_seconds: number;
  max_retries: number;
  reasoning_effort?: string;
}

export interface DataSourceSettings {
  tushare_token_configured: boolean;
  tushare_token_hint?: string | null;
  baostock_supported: boolean;
  baostock_installed: boolean;
  baostock_message: string;
  env_path: string;
}

export interface UpdateDataSourceSettingsRequest {
  tushare_token?: string;
  clear_tushare_token?: boolean;
}

export interface ChannelAdapterStatus {
  name: string;
  display_name: string;
  configured: boolean;
  enabled: boolean;
  available: boolean;
  loaded: boolean;
  running: boolean;
  error?: string;
  install_hint?: string;
}

export interface ChannelRuntimeStatus {
  running: boolean;
  inbound_queue: number;
  outbound_queue: number;
  session_count: number;
  channels: Record<string, ChannelAdapterStatus>;
}

export interface ChannelRuntimeActionResponse extends ChannelRuntimeStatus {
  status: string;
}

export interface ChannelPairingCommandRequest {
  channel: string;
  command: string;
}

export interface ChannelPairingCommandResponse {
  channel: string;
  reply: string;
}

// --- Types matching backend API contracts ---

export interface RunListItem {
  run_id: string;
  status: string;
  created_at: string;
  prompt?: string;
  total_return?: number;
  sharpe?: number;
  codes?: string[];
  start_date?: string;
  end_date?: string;
}

export interface RunDetailParams {
  chart_payload?: "summary";
  chart_symbol?: string;
}

export interface PriceBar {
  time: string;
  timestamp?: string;
  code?: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface TradeMarker {
  time: string;
  timestamp?: string;
  code?: string;
  side: "BUY" | "SELL";
  price: number;
  qty?: number;
  reason?: string;
  text?: string;
}

export interface EquityPoint {
  time: string;
  equity: string | number;
  drawdown: string | number;
}

export interface ValidationData {
  monte_carlo?: {
    actual_sharpe: number;
    actual_max_dd: number;
    p_value_sharpe: number;
    p_value_max_dd: number;
    simulated_sharpe_mean: number;
    simulated_sharpe_std: number;
    simulated_sharpe_p5: number;
    simulated_sharpe_p95: number;
    n_simulations: number;
    n_trades: number;
    error?: string;
  };
  bootstrap?: {
    observed_sharpe: number;
    ci_lower: number;
    ci_upper: number;
    median_sharpe: number;
    prob_positive: number;
    confidence: number;
    n_bootstrap: number;
    error?: string;
  };
  walk_forward?: {
    n_windows: number;
    windows: Array<{
      window: number;
      start: string;
      end: string;
      return: number;
      sharpe: number;
      max_dd: number;
      trades: number;
      win_rate: number;
    }>;
    profitable_windows: number;
    consistency_rate: number;
    return_mean: number;
    return_std: number;
    sharpe_mean: number;
    sharpe_std: number;
    error?: string;
  };
}

export interface RunData {
  status: string;
  run_id: string;
  prompt?: string;
  elapsed_seconds?: number;
  run_directory?: string;
  run_stage?: string;
  run_context?: Record<string, unknown>;

  metrics?: BacktestMetrics;
  artifacts?: ArtifactInfo[];
  run_card?: RunCard;
  validation?: ValidationData;

  chart_symbols?: string[];
  price_series?: Record<string, PriceBar[]>;
  indicator_series?: Record<string, Record<string, IndicatorPoint[]>>;
  trade_markers?: TradeMarker[];
  equity_curve?: EquityPoint[];
  trade_log?: Array<Record<string, string>>;
  run_logs?: Array<{ source?: string; line_number?: number; message?: string }>;
}

export interface RunCard {
  schema_version?: string;
  generated_at?: string;
  run_dir?: string;
  backtest?: Record<string, unknown>;
  reproducibility?: Record<string, unknown>;
  data_sources?: string[];
  metrics?: Record<string, unknown>;
  validation?: unknown;
  warnings?: string[];
  artifacts?: RunCardArtifact[];
  [key: string]: unknown;
}

export interface RunCardArtifact {
  path: string;
  size_bytes: number;
  sha256: string;
}

export interface BacktestMetrics {
  final_value: number;
  total_return: number;
  annual_return: number;
  max_drawdown: number;
  sharpe: number;
  win_rate: number;
  trade_count: number;
  [key: string]: number;
}


export interface IndicatorPoint {
  time: string;
  value: number;
}

export interface ArtifactInfo {
  name: string;
  path: string;
  type: string;
  size: number;
  exists: boolean;
}

export interface PineScriptResult {
  exists: boolean;
  content: string | null;
}

export interface SessionItem {
  session_id: string;
  title?: string;
  status?: string;
  created_at?: string;
  updated_at?: string;
  last_attempt_id?: string;
}

// --- Goal types ---

export type GoalStatus =
  | "active"
  | "paused"
  | "waiting_user"
  | "needs_refresh"
  | "insufficient_evidence"
  | "compliance_blocked"
  | "blocked"
  | "budget_limited"
  | "usage_limited"
  | "complete"
  | "cancelled"
  | "superseded";

export type GoalRiskTier =
  | "research_general"
  | "market_specific_short_term"
  | "personalized_advice_or_position_sizing";

export interface GoalRecord {
  goal_id: string;
  session_id: string;
  status: GoalStatus;
  objective: string;
  ui_summary: string;
  source: string;
  protocol: string;
  risk_tier: GoalRiskTier;
  token_budget?: number | null;
  tokens_used: number;
  turn_budget?: number | null;
  turns_used: number;
  time_budget_seconds?: number | null;
  time_used_seconds: number;
  budget_wrapup_sent: boolean;
  created_at: string;
  updated_at: string;
  completed_at?: string | null;
  recap?: string | null;
}

export interface GoalClaim {
  claim_id: string;
  goal_id: string;
  session_id: string;
  claim_type: string;
  text: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface GoalCriterion {
  criterion_id: string;
  goal_id: string;
  session_id: string;
  text: string;
  required: boolean;
  status: string;
  freshness_requirement?: string | null;
  protocol_step?: string | null;
  created_at: string;
  updated_at: string;
}

export interface GoalEvidence {
  evidence_id: string;
  goal_id: string;
  session_id: string;
  text: string;
  criterion_id?: string | null;
  claim_id?: string | null;
  evidence_type: string;
  tool_call_id?: string | null;
  run_id?: string | null;
  source_provider?: string | null;
  source_type?: string | null;
  source_uri?: string | null;
  symbol_universe: string[];
  benchmark: string[];
  timeframe?: string | null;
  method?: string | null;
  assumptions: Record<string, unknown>;
  artifact_path?: string | null;
  artifact_hash?: string | null;
  retrieved_at: string;
  data_as_of?: string | null;
  freshness_status: string;
  verification_status: string;
  confidence?: string | null;
  caveat?: string | null;
  contradicts_claim_ids: string[];
  created_at: string;
}

export interface GoalSnapshot {
  goal: GoalRecord;
  claims: GoalClaim[];
  criteria: GoalCriterion[];
  evidence: GoalEvidence[];
  evidence_count: number;
}

export interface CreateGoalRequest {
  objective: string;
  criteria?: string[];
  ui_summary?: string;
  protocol?: string;
  risk_tier?: GoalRiskTier;
  token_budget?: number;
  turn_budget?: number;
  time_budget_seconds?: number;
}

export interface AddGoalEvidenceRequest {
  goal_id: string;
  expected_goal_id: string;
  text: string;
  criterion_id?: string | null;
  claim_id?: string | null;
  evidence_type?: string;
  tool_call_id?: string | null;
  run_id?: string | null;
  source_provider?: string | null;
  source_type?: string | null;
  source_uri?: string | null;
  symbol_universe?: string[];
  benchmark?: string[];
  timeframe?: string | null;
  method?: string | null;
  assumptions?: Record<string, unknown>;
  artifact_path?: string | null;
  artifact_hash?: string | null;
  data_as_of?: string | null;
  confidence?: string | null;
  caveat?: string | null;
  contradicts_claim_ids?: string[];
}

export interface UpdateGoalRequest {
  goal_id: string;
  expected_goal_id: string;
  objective?: string;
  ui_summary?: string;
}

export interface UpdateGoalResponse {
  goal: GoalRecord;
  snapshot: GoalSnapshot;
}

export interface AddGoalEvidenceResponse {
  evidence: GoalEvidence;
  snapshot: GoalSnapshot;
}

export interface GoalAuditRowRequest {
  criterion_id: string;
  result: string;
  evidence_ids?: string[];
  notes?: string;
}

export interface UpdateGoalStatusRequest {
  goal_id: string;
  expected_goal_id: string;
  status: GoalStatus;
  audit?: GoalAuditRowRequest[];
  recap?: string | null;
}

export interface UpdateGoalStatusResponse {
  goal: GoalRecord;
  snapshot: GoalSnapshot;
}

// --- Alpha Zoo types ---

export interface AlphaListParams {
  zoo?: string;
  theme?: string;
  universe?: string;
  limit?: number;
}

export interface AlphaSummary {
  id: string;
  zoo: string;
  theme: string[];
  universe: string[];
  nickname?: string;
  decay_horizon?: number | null;
  min_warmup_bars?: number | null;
  requires_sector?: boolean;
}

export interface AlphaListResponse {
  status: string;
  alphas: AlphaSummary[];
  total: number;
  returned: number;
  truncated: boolean;
}

export interface AlphaDetail {
  id: string;
  zoo: string;
  module_path?: string;
  meta: Record<string, unknown>;
}

export interface AlphaDetailResponse {
  status: string;
  alpha: AlphaDetail;
  source_code: string;
}

export interface AlphaBenchRequest {
  zoo: string;
  universe: string;
  period: string;
  top?: number;
}

export interface AlphaBenchTopRow {
  id: string;
  ic_mean: number;
  ir: number;
  theme: string[];
  formula_latex: string;
  category: "alive" | "reversed" | "dead";
}

export interface AlphaBenchResult {
  alive: number;
  reversed: number;
  dead: number;
  skipped?: number;
  top5_by_ir: AlphaBenchTopRow[];
  dead_examples: AlphaBenchTopRow[];
  by_theme: Record<string, { alive: number; reversed: number; dead: number }>;
}

export interface AlphaCompareRequest {
  alpha_ids: string[];
  universe: string;
  period: string;
  /** One of: ir | ic_mean | ic_positive_ratio | ic_count (default ir). */
  sort?: string;
}

export interface AlphaCompareRow {
  rank: number;
  id: string;
  zoo: string;
  ic_mean: number;
  ic_std: number;
  ir: number;
  ic_positive_ratio: number;
  ic_count: number;
  /** `delta_<sort>_vs_best` — gap to the top-ranked alpha on the active metric. */
  [deltaKey: string]: number | string;
}

export interface AlphaCompareSkip {
  id: string;
  reason: string;
}

export interface AlphaCompareResult {
  universe: string;
  period: string;
  sort: string;
  n_compared: number;
  n_skipped: number;
  winner: string;
  ranking: AlphaCompareRow[];
  skipped: AlphaCompareSkip[];
}

// --- Connector runtime channel types ---

/** One mandate profile inside a `mandate.proposal` event (SPEC Consent §1). */
export interface MandateProfile {
  ordinal: number;
  label: string;
  /** Concrete ticker list, or a structural universe descriptor (e.g. "tech_sector"). */
  universe: string[] | string;
  max_order_usd: number;
  daily_trade_cap: number;
  /** "none" for cash-only, otherwise a leverage descriptor/multiple. */
  leverage: string | number;
  instruments: string[];
  notes?: string;
}

/** Account block of a `mandate.proposal` event. */
export interface MandateProposalAccount {
  broker: string;
  type: string;
  funded_by: string;
}

/** Payload of the `mandate.proposal` SSE event (SPEC Consent §1). */
export interface MandateProposal {
  type?: string;
  proposal_id: string;
  session_id?: string;
  intent_normalized?: string;
  account?: MandateProposalAccount;
  ceilings_ref?: string;
  profiles: MandateProfile[];
  funding_note?: string;
  halt_note?: string;
  /** Present only when this proposal was triggered by a mandate breach (SPEC Consent §3). */
  reauth_for?: { breach_id?: string } | null;
}

/** Payload of the `mandate.committed` SSE event (SPEC Consent §1 COMMIT). */
export interface MandateCommitted {
  proposal_id?: string;
  mandate_id?: string;
  consent_record_id?: string;
  selected_ordinal?: number;
  broker?: string;
  /** Resolved limits, surfaced for the compact active-mandate badge. */
  max_order_usd?: number;
  daily_trade_cap?: number;
  expires_at?: string;
}

/** Payload of the `live.halted` SSE event (SPEC Consent §4). */
export interface LiveHalted {
  broker?: string | null;
  tripped_at?: string;
  by?: string;
  reason?: string;
}

/** Payload of the `live.action` SSE event (SPEC Consent §5 audit notify). */
export interface LiveAction {
  audit_id?: string;
  ts?: string;
  kind: string;
  intent_normalized?: string;
  outcome?: string;
  broker?: string;
  remote_tool?: string;
  error?: string | null;
}

export interface CommitMandateRequest {
  broker: string;
  proposal_id: string;
  selected_ordinal: number;
  /** Present only on the adjust path (SPEC Consent §3); null otherwise. */
  adjustments?: Record<string, unknown> | null;
  /** Explicit affirmative consent; the surface sets it on the user's click. */
  consent_ack: boolean;
  session_id?: string;
  account_ref?: string;
  lifetime_days?: number;
}

export interface CommitMandateResponse {
  mandate_id: string;
  consent_record_id: string;
  selected_ordinal?: number;
  broker?: string;
  max_order_usd?: number;
  daily_trade_cap?: number;
  expires_at?: string;
}

export interface HaltLiveResponse {
  halted: boolean;
  broker?: string | null;
  reason: string;
  sentinel: string;
}

export interface LiveAuthorizeRequest {
  broker: string;
}

export interface LiveAuthorizeResponse {
  broker: string;
  connector_profile: string;
  oauth_token_present: boolean;
  instruction: string;
  note?: string;
}

/** Mandate limits surfaced inside a `GET /live/status` broker entry (SPEC §7.5). */
export interface LiveMandateLimits {
  max_order_notional_usd?: number;
  max_total_exposure_usd?: number;
  max_leverage?: number;
  max_trades_per_day?: number;
  allowed_instruments?: string[];
  account_funding_usd?: number;
  [key: string]: unknown;
}

/** Active mandate block of a `GET /live/status` broker entry. */
export interface LiveMandateStatus {
  broker?: string;
  mandate_id?: string;
  account_ref?: string;
  created_at?: string;
  limits?: LiveMandateLimits;
  /** ISO timestamp the mandate auto-expires (SPEC §7.5 #7 proactive expiry). */
  expires_at?: string;
  expires_in_seconds?: number | null;
  expired?: boolean;
}

/** Runner liveness block of a `GET /live/status` broker entry (SPEC §7.5 #3). */
export interface LiveRunnerLiveness {
  broker?: string;
  alive: boolean;
  /** Unix epoch seconds of the last heartbeat tick; null if the runner never started. */
  last_tick?: number | string | null;
  last_tick_age_seconds?: number | null;
}

export interface LiveBrokerAuthStatus {
  broker: string;
  oauth_token_present: boolean;
  is_live_broker: boolean;
  /** Optional during rolling upgrades from OAuth-only runtime responses. */
  profile_id?: string | null;
  transport?: string | null;
  connection_state?: string | null;
  configured?: boolean | null;
  credential_source?: string | null;
  sdk_installed?: boolean | null;
  last_checked_at?: string | null;
  environment_identity?: string | null;
  readonly?: boolean | null;
  capabilities?: string[] | null;
  error_code?: string | null;
  error?: string | null;
}

export interface ConnectorVerifyResponse {
  status?: string;
  profile_id?: string | null;
  transport?: string | null;
  connection_state?: string | null;
  configured?: boolean | null;
  credential_source?: string | null;
  sdk_installed?: boolean | null;
  last_checked_at?: string | null;
  environment_identity?: string | null;
  readonly?: boolean | null;
  capabilities?: string[] | null;
  error_code?: string | null;
  error?: string | null;
  [key: string]: unknown;
}

/** One broker entry in the `GET /live/status` response. */
export interface LiveBrokerStatus {
  auth: LiveBrokerAuthStatus;
  mandate?: LiveMandateStatus | null;
  runner: LiveRunnerLiveness;
  halted: boolean;
}

/** Response of `GET /live/status` (SPEC §7.5 runner status panel + C2). */
export interface LiveStatus {
  brokers: LiveBrokerStatus[];
  global_halted: boolean;
}

/** Response of `POST /live/runner/start|stop`. */
export interface LiveRunnerResponse {
  broker: string;
  started?: boolean;
  already_running?: boolean;
  stopped?: boolean;
  was_running?: boolean;
}

export interface MessageItem {
  message_id: string;
  session_id: string;
  role: string;
  content: string;
  created_at: string;
  linked_attempt_id?: string;
  metadata?: Record<string, unknown>;
}
