import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import deskFixture from "./fixtures/orderBlockDesk.json";
import chartFixture from "./fixtures/orderBlockChart.json";

// Engine output on real NSE daily bars to 4 Dec 2026 (12 large stocks), saved from order_block_desk.py.
const desk = vi.fn();
const chart = vi.fn();
const options = vi.fn();
vi.mock("@/lib/orderBlockApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/orderBlockApi")>()),
  orderBlocks: { desk: (...a: unknown[]) => desk(...a), chart: (...a: unknown[]) => chart(...a), options: (...a: unknown[]) => options(...a) },
}));
// The canvas chart can't draw in the test browser; the page around it is what's under test.
vi.mock("@/components/orderblocks/ObChart", () => ({ ObChart: () => <div data-testid="ob-chart" /> }));

import { OrderBlocks } from "@/pages/OrderBlocks";

const renderAt = (path = "/suggestions/orderblocks") =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <OrderBlocks />
    </MemoryRouter>,
  );

describe("Order block page", () => {
  beforeEach(() => {
    desk.mockResolvedValue({ ok: true, data: deskFixture });
    chart.mockResolvedValue({ ok: true, data: chartFixture });
    options.mockResolvedValue({ ok: true, data: { available: false, reason: "The option chain needs the owner's Kite login on this server." } });
  });

  it("shows both boards strongest first, with the honest note", async () => {
    renderAt();
    expect(await screen.findByText("Bullish board")).toBeInTheDocument();
    expect(desk).toHaveBeenCalledWith("fno");
    const bull = screen.getByText("Bullish board").closest("section")!;
    const names = within(bull).getAllByRole("button").map((b) => b.textContent ?? "");
    expect(names[0]).toContain(deskFixture.bullish[0].symbol);
    expect(screen.getByText(/What this ranking can and can't tell you/)).toBeInTheDocument();
    expect(screen.getByText(/the F&O list needs Kite/)).toBeInTheDocument();
  });

  it("ranks setups with a plan and a checklist", async () => {
    renderAt("/suggestions/orderblocks?tab=setups");
    const top = deskFixture.setups[0];
    expect(await screen.findByRole("button", { name: top.symbol })).toBeInTheDocument();
    expect(screen.getAllByText(/Buy zone|Sell zone/).length).toBe(deskFixture.setups.length);
    expect(screen.getAllByText("Futures open interest agrees").length).toBeGreaterThan(0);
  });

  it("filters the X-Ray", async () => {
    renderAt("/suggestions/orderblocks?tab=xray");
    expect(await screen.findByText(`${deskFixture.rows.length} of ${deskFixture.rows.length}`)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Bullish blocks" }));
    const longs = deskFixture.rows.filter((r) => r.block?.side === "LONG").length;
    expect(screen.getByText(`${longs} of ${deskFixture.rows.length}`)).toBeInTheDocument();
    expect(screen.getByText("Long build-up")).toBeInTheDocument();
  });

  it("opens a chart from the board and loads option walls on request", async () => {
    renderAt();
    const sym = deskFixture.bullish[0].symbol;
    await userEvent.click(await screen.findByRole("button", { name: new RegExp(`^\\d+${sym}`) }));
    expect(await screen.findByTestId("ob-chart")).toBeInTheDocument();
    expect(chart).toHaveBeenCalledWith(sym, "1d");
    await userEvent.click(screen.getByRole("button", { name: /Load option walls/ }));
    expect(await screen.findByText(/needs the owner's Kite login/)).toBeInTheDocument();
  });
});
