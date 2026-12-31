import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { Documents } from "./Documents";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const READY = {
  id: "d1",
  title: "Annual leave",
  departments: ["HR"],
  status: "ready",
  error: null,
  in_use: true,
};

interface Sent {
  method: string;
  url: string;
  body: unknown;
}

// The server: a list that each test sets, and a record of every change asked for.
function server(lists: object[][], change: () => Response = () => new Response(null, { status: 204 })) {
  const sent: Sent[] = [];
  let listed = 0;
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (method !== "GET") {
      sent.push({ method, url, body: init?.body });
      return Promise.resolve(change());
    }
    if (url === "/api/admin/departments") return Promise.resolve(Response.json(["HR", "IT"]));
    listed += 1;
    return Promise.resolve(Response.json(lists.length > 1 ? lists.shift() : lists[0]));
  });
  return { sent, listed: () => listed };
}

function show(onEnded = vi.fn()) {
  render(<Documents token={() => Promise.resolve("t0ken")} onEnded={onEnded} />);
  return onEnded;
}

async function row(title: string) {
  return within((await screen.findByRole("heading", { name: title })).closest("li") as HTMLElement);
}

function file(name = "policy.txt") {
  return new File(["25 days"], name, { type: "text/plain" });
}

test.each([
  [{ status: "queued", in_use: false }, "Queued"],
  [{ status: "processing", in_use: false }, "Processing"],
  [{ status: "ready", in_use: true }, "Ready"],
  [{ status: "failed", in_use: false, error: "No text found" }, "Failed: No text found"],
  [
    { status: "failed", in_use: true, error: "No text found" },
    "The new file failed: No text found. The previous one is still in use.",
  ],
  [{ status: "queued", in_use: true }, "Queued. The previous file is still in use."],
])("the status of %o is shown", async (changes, text) => {
  server([[{ ...READY, ...changes }]]);
  show();

  expect((await row("Annual leave")).getByText(text)).toBeTruthy();
});

test("departments are shown, and their absence is pointed out", async () => {
  server([[READY, { ...READY, id: "d2", title: "Parking", departments: [] }]]);
  show();

  expect((await row("Annual leave")).getByText("Departments: HR")).toBeTruthy();
  expect((await row("Parking")).getByText("No department: not used in answers")).toBeTruthy();
});

test("a file is uploaded with its title and departments", async () => {
  const { sent } = server([[]], () => Response.json(READY, { status: 201 }));
  show();
  const form = within(await screen.findByRole("form", { name: "Upload a document" }));
  expect(form.getByText(/No department chosen/)).toBeTruthy();

  fireEvent.change(form.getByLabelText("File"), { target: { files: [file()] } });
  fireEvent.change(form.getByLabelText("Title (optional)"), { target: { value: "Leave" } });
  fireEvent.click(await form.findByLabelText("HR"));
  expect(form.queryByText(/No department chosen/)).toBeNull();
  fireEvent.submit(screen.getByRole("form", { name: "Upload a document" }));

  await waitFor(() => {
    expect(sent).toHaveLength(1);
  });
  expect(sent[0]?.url).toBe("/api/admin/documents");
  expect(sent[0]?.method).toBe("POST");
  const body = sent[0]?.body as FormData;
  expect((body.get("file") as File).name).toBe("policy.txt");
  expect(body.get("title")).toBe("Leave");
  expect(body.getAll("departments")).toEqual(["HR"]);
});

test.each([
  [413, "Files are limited to 20 MB."],
  [415, "Only PDF, Word (.docx) and text files can be uploaded."],
  [422, "Check that the file is not empty and the title is at most 200 characters."],
  [409, "Your organisation is not set up yet."],
])("an upload refused with %i says why", async (status, message) => {
  server([[]], () => new Response("{}", { status }));
  show();
  const form = within(await screen.findByRole("form", { name: "Upload a document" }));

  fireEvent.change(form.getByLabelText("File"), { target: { files: [file()] } });
  fireEvent.submit(screen.getByRole("form", { name: "Upload a document" }));

  expect(await screen.findByText(message)).toBeTruthy();
});

test("an upload over the organisation's limit says when to try again", async () => {
  const message =
    "Your organisation has reached its upload limit for today. It resets at 00:00 UTC.";
  const body = JSON.stringify({ detail: { code: "upload_quota", message } });
  server([[]], () => new Response(body, { status: 429 }));
  show();
  const form = await screen.findByRole("form", { name: "Upload a document" });

  fireEvent.change(within(form).getByLabelText("File"), { target: { files: [file()] } });
  fireEvent.submit(form);

  expect(await screen.findByText(message)).toBeTruthy();
});

test("departments are changed", async () => {
  const { sent } = server([[READY]]);
  show();
  const item = await row("Annual leave");

  fireEvent.click(item.getByRole("button", { name: "Change departments" }));
  fireEvent.click(item.getByLabelText("IT"));
  fireEvent.click(item.getByLabelText("HR"));
  fireEvent.click(item.getByRole("button", { name: "Save" }));

  await waitFor(() => {
    expect(sent).toHaveLength(1);
  });
  expect(sent[0]).toEqual({
    method: "PUT",
    url: "/api/admin/documents/d1/departments",
    body: JSON.stringify({ departments: ["IT"] }),
  });
});

test("a file is replaced", async () => {
  const { sent } = server([[READY]], () => Response.json(READY, { status: 201 }));
  show();
  const item = await row("Annual leave");

  fireEvent.change(item.getByLabelText("Replace file"), { target: { files: [file("new.txt")] } });

  await waitFor(() => {
    expect(sent).toHaveLength(1);
  });
  expect(sent[0]?.url).toBe("/api/admin/documents/d1/versions");
  expect(((sent[0]?.body as FormData).get("file") as File).name).toBe("new.txt");
});

test("deleting needs a second, explicit step", async () => {
  const { sent } = server([[READY], []]);
  show();
  const item = await row("Annual leave");

  fireEvent.click(item.getByRole("button", { name: "Delete" }));
  fireEvent.click(item.getByRole("button", { name: "Cancel" }));
  fireEvent.click(item.getByRole("button", { name: "Delete" }));
  expect(sent).toEqual([]);
  expect(item.getByText(/cannot be undone/)).toBeTruthy();
  fireEvent.click(item.getByRole("button", { name: "Delete permanently" }));

  await screen.findByText("No documents yet.");
  expect(sent[0]?.method).toBe("DELETE");
  expect(sent[0]?.url).toBe("/api/admin/documents/d1");
});

test("the list is refreshed while something is being processed, and then left alone", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const { listed } = server([[{ ...READY, status: "queued", in_use: false }], [READY]]);
  show();
  await screen.findByText("Queued");

  await act(() => vi.advanceTimersByTimeAsync(3000));
  await screen.findByText("Ready");
  await act(() => vi.advanceTimersByTimeAsync(30_000));

  expect(listed()).toBe(2);
});

test("titles and errors stay plain text", async () => {
  const payload = '<img src=x onerror="alert(1)">';
  server([[{ ...READY, title: payload, status: "failed", in_use: false, error: payload }]]);
  show();

  await screen.findByRole("heading", { name: payload });

  expect(document.querySelector("img, script, a")).toBeNull();
});

test("an ended sign-in is reported upwards", async () => {
  vi.stubGlobal("fetch", () => Promise.resolve(new Response("{}", { status: 401 })));
  const onEnded = show();

  await waitFor(() => {
    expect(onEnded).toHaveBeenCalled();
  });
});
