import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { Ratings } from "./Ratings";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const POOR = {
  id: "m1",
  question: "How much holiday?",
  answer: "25 days.",
  documents: ["Annual leave"],
  rating: -1,
  comment: "Out of date",
  rated_at: "2026-12-30T10:00:00Z",
};
const GOOD = { ...POOR, id: "m2", question: "Sick pay?", rating: 1, comment: null };

function server(...replies: Response[]) {
  const fetch = vi.fn<typeof window.fetch>(() => {
    const next = replies.shift();
    return next ? Promise.resolve(next) : Promise.reject(new Error("no reply left"));
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function show(onEnded = vi.fn()) {
  render(<Ratings token={() => Promise.resolve("t0ken")} onEnded={onEnded} />);
  return onEnded;
}

test("poor ratings are listed with the question, answer, comment and documents", async () => {
  const fetch = server(Response.json([POOR]));
  show();

  const item = await screen.findByRole("listitem");

  for (const part of ["How much holiday?", "25 days.", "Out of date", "Annual leave", "2026"]) {
    expect(item.textContent).toContain(part);
  }
  expect(item.textContent).toContain("Not helpful");
  expect(fetch.mock.calls[0]?.[0]).toBe("/api/admin/ratings");
});

test("all ratings are shown when asked for", async () => {
  const fetch = server(Response.json([POOR]), Response.json([GOOD, POOR]));
  show();
  await screen.findByRole("listitem");

  fireEvent.click(screen.getByLabelText("Show helpful ratings too"));

  expect(await screen.findByText("Sick pay?")).toBeTruthy();
  expect(fetch.mock.calls[1]?.[0]).toBe("/api/admin/ratings?include_good=true");
});

test("a withheld answer says why", async () => {
  server(Response.json([{ ...POOR, answer: null }]));
  show();

  expect(await screen.findByText(/answer text is not shown/)).toBeTruthy();
});

test("markup in a rating stays plain text", async () => {
  server(Response.json([{ ...POOR, comment: "<img src=x onerror=alert(1)>" }]));
  show();

  expect(await screen.findByText(/<img src=x/)).toBeTruthy();
  expect(document.querySelector("img")).toBeNull();
});

test("a failure is reported and an ended sign-in is passed on", async () => {
  server(new Response("{}", { status: 500 }));
  show();
  expect((await screen.findByRole("alert")).textContent).toContain("Something went wrong");
  cleanup();

  server(new Response("{}", { status: 401 }));
  const onEnded = show();
  await vi.waitFor(() => {
    expect(onEnded).toHaveBeenCalled();
  });
});
