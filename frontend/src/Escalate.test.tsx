import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { Escalate } from "./Escalate";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const PREVIEW = {
  question: "Can I bring a dog?",
  email: "asker@tenant-a.example",
  recipient: "support@tenant-a.example",
  raised: false,
};

function server(...replies: Response[]) {
  const fetch = vi.fn<typeof window.fetch>(() => {
    const next = replies.shift();
    return next ? Promise.resolve(next) : Promise.reject(new Error("no reply left"));
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function show(onEnded = vi.fn()) {
  render(<Escalate answerId="m1" token={() => Promise.resolve("t0ken")} onEnded={onEnded} />);
  return onEnded;
}

const open = () => {
  fireEvent.click(screen.getByRole("button", { name: "Ask a person" }));
};

test("what will be sent is shown, and nothing is sent until confirmed", async () => {
  const fetch = server(Response.json(PREVIEW));
  show();
  open();

  expect(await screen.findByText("Can I bring a dog?")).toBeTruthy();
  const text = document.body.textContent;
  expect(text).toContain("asker@tenant-a.example");
  expect(text).toContain("support@tenant-a.example");
  expect(fetch.mock.calls.map((c) => [c[0], c[1]?.method])).toEqual([
    ["/api/answers/m1/escalation", "GET"],
  ]);

  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByText("Can I bring a dog?")).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
});

test("confirming raises the ticket", async () => {
  const fetch = server(Response.json(PREVIEW), new Response(null, { status: 204 }));
  show();
  open();

  fireEvent.click(await screen.findByRole("button", { name: "Send" }));

  expect(await screen.findByText(/will be emailed to your support team/)).toBeTruthy();
  expect(fetch.mock.calls[1]?.[1]?.method).toBe("POST");
  expect(screen.queryByRole("button", { name: "Send" })).toBeNull();
});

test("an answer already escalated cannot be sent again", async () => {
  server(Response.json({ ...PREVIEW, raised: true }));
  show();
  open();

  expect(await screen.findByText(/already asked for help/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Send" })).toBeNull();
});

test("an account that cannot escalate is told so", async () => {
  server(new Response("{}", { status: 409 }));
  show();
  open();

  expect(await screen.findByText(/not set up for your account/)).toBeTruthy();
});

test("a failure leaves the choice open, and markup stays plain text", async () => {
  server(
    Response.json({ ...PREVIEW, question: "<img src=x onerror=alert(1)>" }),
    new Response("{}", { status: 500 }),
  );
  show();
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Send" }));

  expect(await screen.findByText("Something went wrong. Please try again.")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Send" })).toBeTruthy();
  expect(document.querySelector("img")).toBeNull();
});

test("an ended sign-in is passed on", async () => {
  server(new Response("{}", { status: 401 }));
  const onEnded = show();
  open();

  await vi.waitFor(() => {
    expect(onEnded).toHaveBeenCalled();
  });
});
