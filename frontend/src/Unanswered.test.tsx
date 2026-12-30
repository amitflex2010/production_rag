import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { Unanswered } from "./Unanswered";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const QUESTION = { id: "q1", question: "Can I bring a dog?", asked_at: "2026-12-29T10:00:00Z" };

function server(...replies: Response[]) {
  const fetch = vi.fn<typeof window.fetch>(() => {
    const next = replies.shift();
    return next ? Promise.resolve(next) : Promise.reject(new Error("no reply left"));
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function show(onEnded = vi.fn()) {
  render(<Unanswered token={() => Promise.resolve("t0ken")} onEnded={onEnded} />);
  return onEnded;
}

test("each question is shown with its date", async () => {
  const fetch = server(Response.json([QUESTION]));
  show();

  expect(await screen.findByText("Can I bring a dog?")).toBeTruthy();
  expect(screen.getByRole("listitem").textContent).toContain("2026");
  expect(fetch.mock.calls[0]?.[0]).toBe("/api/admin/questions");
});

test("marking a question resolved sends it and shows what is left", async () => {
  const fetch = server(
    Response.json([QUESTION]),
    new Response(null, { status: 204 }),
    Response.json([]),
  );
  show();

  fireEvent.click(await screen.findByRole("button", { name: "Mark resolved" }));

  expect(await screen.findByText("No unanswered questions.")).toBeTruthy();
  expect(fetch.mock.calls[1]?.[0]).toBe("/api/admin/questions/q1/resolve");
  expect(fetch.mock.calls[1]?.[1]?.method).toBe("POST");
});

test("a failure is reported and the question stays", async () => {
  server(Response.json([QUESTION]), new Response("{}", { status: 500 }), Response.json([QUESTION]));
  show();

  fireEvent.click(await screen.findByRole("button", { name: "Mark resolved" }));

  expect((await screen.findByRole("alert")).textContent).toContain("Something went wrong");
  expect(screen.getByText("Can I bring a dog?")).toBeTruthy();
});

test("markup in a question stays plain text", async () => {
  server(Response.json([{ ...QUESTION, question: "<img src=x onerror=alert(1)>" }]));
  show();

  expect(await screen.findByText("<img src=x onerror=alert(1)>")).toBeTruthy();
  expect(document.querySelector("img")).toBeNull();
});

test("an ended sign-in is passed on", async () => {
  server(new Response("{}", { status: 401 }));
  const onEnded = show();

  await vi.waitFor(() => {
    expect(onEnded).toHaveBeenCalled();
  });
});
