import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { App } from "./App";
import type { Auth, Session } from "./auth";

afterEach(() => {
  lists = [[]];
  roles = ["employee"];
  cleanup();
  vi.unstubAllGlobals();
});

const SOURCE = { document_id: "d1", title: "Annual leave", heading: "Entitlement", page: null };
const DOCUMENT = {
  id: "d1",
  title: "Annual leave",
  sections: [
    { heading: "Entitlement", page: null, text: "You get 25 days." },
    { heading: "Carry over", page: null, text: "Five days carry over." },
  ],
};

function fakeAuth(signedIn = true) {
  const session: Session | null = signedIn ? { token: "t0ken", name: "hr.user" } : null;
  return {
    start: vi.fn(() => Promise.resolve(session)),
    session: vi.fn(() => Promise.resolve(session)),
    signIn: vi.fn(() => Promise.resolve()),
    signOut: vi.fn(() => Promise.resolve()),
  } satisfies Auth;
}

// The reply arrives in awkward pieces: a line, and even a character, can be cut in two.
function stream(events: object[]): Response {
  const bytes = new TextEncoder().encode(events.map((e) => JSON.stringify(e) + "\n").join(""));
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (let at = 0; at < bytes.length; at += 7) controller.enqueue(bytes.slice(at, at + 7));
      controller.close();
    },
  });
  return new Response(body, { status: 200 });
}

function answer(text: string, sources: object[] = [SOURCE]): Response {
  return stream([
    { type: "text", text },
    { type: "done", answered: sources.length > 0, sources },
  ]);
}

// What the list of saved chats returns, one entry per request; the last one repeats.
let lists: object[][] = [[]];
// The signed-in user's roles, asked for once per sign-in.
let roles = ["employee"];

// The list is answered apart, so that the recorded calls are the ones a test is about.
function replies(...responses: Response[]) {
  const fetch = vi.fn<typeof window.fetch>(() => {
    const next = responses.shift();
    return next ? Promise.resolve(next) : Promise.reject(new Error("no reply left"));
  });
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
    if (url === "/api/me") return Promise.resolve(Response.json({ roles }));
    if (url !== "/api/conversations") return fetch(url, init);
    return Promise.resolve(Response.json(lists.length > 1 ? lists.shift() : lists[0]));
  });
  return fetch;
}

async function ask(question: string) {
  fireEvent.change(await screen.findByLabelText("Your question"), { target: { value: question } });
  fireEvent.click(screen.getByRole("button", { name: "Ask" }));
}

test("shows the assistant heading", () => {
  render(<App auth={fakeAuth()} />);

  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Helpdesk assistant");
});

test("someone signed out is offered sign-in and no question box", async () => {
  const auth = fakeAuth(false);
  render(<App auth={auth} />);

  fireEvent.click(await screen.findByRole("button", { name: "Sign in" }));

  expect(auth.signIn).toHaveBeenCalledOnce();
  expect(screen.queryByLabelText("Your question")).toBeNull();
});

test("a question is sent with the token and the streamed answer is shown with sources", async () => {
  const fetch = replies(
    stream([
      { type: "text", text: "You get " },
      { type: "text", text: "25 days — each year." },
      { type: "done", answered: true, sources: [SOURCE] },
    ]),
  );
  render(<App auth={fakeAuth()} />);

  await ask("How much holiday?");

  await screen.findByText("You get 25 days — each year.");
  expect(await screen.findByRole("button", { name: "Annual leave — Entitlement" })).toBeTruthy();
  const [url, init] = fetch.mock.calls[0] ?? [];
  expect(url).toBe("/api/questions/stream");
  expect(init?.body).toBe(JSON.stringify({ question: "How much holiday?" }));
  expect(new Headers(init?.headers).get("Authorization")).toBe("Bearer t0ken");
});

test("opening a source shows the document and marks the cited section", async () => {
  const fetch = replies(answer("25 days."), Response.json(DOCUMENT));
  render(<App auth={fakeAuth()} />);
  await ask("How much holiday?");

  fireEvent.click(await screen.findByRole("button", { name: "Annual leave — Entitlement" }));

  await screen.findByText("Five days carry over.");
  expect(fetch.mock.calls[1]?.[0]).toBe("/api/documents/d1/text");
  expect(screen.getByText("You get 25 days.").closest("section")?.getAttribute("aria-current")).toBe(
    "true",
  );
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  expect(screen.queryByText("Five days carry over.")).toBeNull();
});

test("opening a source moves to the document, which is below the answers", async () => {
  replies(answer("25 days."), Response.json(DOCUMENT));
  render(<App auth={fakeAuth()} />);
  await ask("How much holiday?");

  fireEvent.click(await screen.findByRole("button", { name: "Annual leave — Entitlement" }));

  // Focusing scrolls there, and tells a screen reader that something opened.
  await waitFor(() => {
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Annual leave" }));
  });
});

test("choosing the open source again moves back to it", async () => {
  replies(answer("25 days."), Response.json(DOCUMENT), Response.json(DOCUMENT));
  render(<App auth={fakeAuth()} />);
  await ask("How much holiday?");
  const source = await screen.findByRole("button", { name: "Annual leave — Entitlement" });
  fireEvent.click(source);
  await screen.findByText("Five days carry over.");
  screen.getByLabelText("Your question").focus();

  fireEvent.click(source);

  await waitFor(() => {
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Annual leave" }));
  });
});

test("a source that may no longer be opened says so", async () => {
  replies(answer("25 days."), new Response("{}", { status: 404 }));
  render(<App auth={fakeAuth()} />);
  await ask("How much holiday?");

  fireEvent.click(await screen.findByRole("button", { name: "Annual leave — Entitlement" }));

  await screen.findByText("This document is no longer available.");
});

test("scripts and markup in answers and documents stay plain text", async () => {
  const payload = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
  const link = "[click](javascript:alert(3))";
  replies(
    answer(`${payload} ${link}`, [{ ...SOURCE, title: payload }]),
    Response.json({
      id: "d1",
      title: payload,
      sections: [{ heading: payload, page: null, text: link }],
    }),
  );
  const { container } = render(<App auth={fakeAuth()} />);
  await ask(payload);

  fireEvent.click(await screen.findByRole("button", { name: `${payload} — Entitlement` }));
  await screen.findByRole("button", { name: "Close" });

  expect(container.querySelector("img, script, a, iframe")).toBeNull();
  expect(container.textContent).toContain(link);
});

test("an outage is reported and another question can be asked", async () => {
  replies(new Response("{}", { status: 503 }), answer("Yes."));
  render(<App auth={fakeAuth()} />);
  await ask("First?");
  await screen.findByText("Answers are temporarily unavailable. Please try again.");

  await ask("Second?");

  await screen.findByText("Yes.");
});

test("a reply that breaks off is not presented as a whole answer", async () => {
  replies(stream([{ type: "text", text: "You get" }]));
  render(<App auth={fakeAuth()} />);

  await ask("How much holiday?");

  await screen.findByText("Something went wrong. Please try again.");
});

test("an ended sign-in leads back to the sign-in button", async () => {
  replies(new Response("{}", { status: 401 }));
  render(<App auth={fakeAuth()} />);

  await ask("How much holiday?");

  await screen.findByRole("button", { name: "Sign in" });
  expect(screen.getByText("Your sign-in has ended. Please sign in again.")).toBeTruthy();
});

test("signing out is passed to the identity provider", async () => {
  const auth = fakeAuth();
  render(<App auth={auth} />);

  fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));

  await waitFor(() => {
    expect(auth.signOut).toHaveBeenCalledOnce();
  });
});

function started(id: string, text: string, sources: object[] = [SOURCE]): Response {
  return stream([
    { type: "conversation", id },
    { type: "text", text },
    { type: "done", answered: true, sources },
  ]);
}

function body(init: RequestInit | undefined): unknown {
  return JSON.parse(init?.body as string);
}

const CHAT = { id: "c1", title: "How much holiday?", created_at: "2026-12-28T10:00:00Z" };
const SAVED = {
  id: "c1",
  turns: [
    {
      question: "How much holiday?",
      answer: "You get 25 days.",
      answered: true,
      hidden: false,
      sources: [{ document_id: "d1", title: "Annual leave" }],
    },
  ],
};

test("a follow-up is sent in the conversation the first question started", async () => {
  const fetch = replies(started("c1", "25 days."), started("c1", "10 days."));
  render(<App auth={fakeAuth()} />);
  await ask("How much holiday?");
  await screen.findByText("25 days.");

  await ask("And sickness?");
  await screen.findByText("10 days.");

  expect(body(fetch.mock.calls[0]?.[1])).toEqual({ question: "How much holiday?" });
  expect(body(fetch.mock.calls[1]?.[1])).toEqual({
    question: "And sickness?",
    conversation_id: "c1",
  });
});

test("a follow-up after a reply that broke off stays in the same conversation", async () => {
  const fetch = replies(stream([{ type: "conversation", id: "c1" }]), started("c1", "Yes."));
  render(<App auth={fakeAuth()} />);
  await ask("First?");
  await screen.findByText("Something went wrong. Please try again.");

  await ask("Second?");
  await screen.findByText("Yes.");

  expect(body(fetch.mock.calls[1]?.[1])).toEqual({ question: "Second?", conversation_id: "c1" });
});

test("a saved chat can be reopened and continued", async () => {
  lists = [[CHAT]];
  const fetch = replies(Response.json(SAVED), started("c1", "10 days."));
  render(<App auth={fakeAuth()} />);

  fireEvent.click(await screen.findByRole("button", { name: "How much holiday?" }));
  await screen.findByText("You get 25 days.");
  await ask("And sickness?");
  await screen.findByText("10 days.");

  expect(fetch.mock.calls[0]?.[0]).toBe("/api/conversations/c1");
  expect(body(fetch.mock.calls[1]?.[1])).toEqual({
    question: "And sickness?",
    conversation_id: "c1",
  });
});

test("a new chat starts empty and belongs to no earlier conversation", async () => {
  const fetch = replies(started("c1", "25 days."), started("c2", "Yes."));
  render(<App auth={fakeAuth()} />);
  await ask("How much holiday?");
  await screen.findByText("25 days.");

  fireEvent.click(screen.getByRole("button", { name: "New chat" }));
  expect(screen.queryByText("25 days.")).toBeNull();
  await ask("Parking?");
  await screen.findByText("Yes.");

  expect(body(fetch.mock.calls[1]?.[1])).toEqual({ question: "Parking?" });
});

test("a chat appears in the list once its first question is answered", async () => {
  lists = [[], [CHAT]];
  replies(started("c1", "25 days."));
  render(<App auth={fakeAuth()} />);

  await ask("How much holiday?");

  expect(await screen.findByRole("button", { name: "How much holiday?" })).toBeTruthy();
});

test("a source in a reopened chat opens the document without marking a section", async () => {
  lists = [[CHAT]];
  replies(
    Response.json(SAVED),
    Response.json({
      id: "d1",
      title: "Annual leave",
      sections: [{ heading: null, page: null, text: "Plain words." }],
    }),
  );
  render(<App auth={fakeAuth()} />);
  fireEvent.click(await screen.findByRole("button", { name: "How much holiday?" }));

  fireEvent.click(await screen.findByRole("button", { name: "Annual leave" }));

  const section = (await screen.findByText("Plain words.")).closest("section");
  expect(section?.getAttribute("aria-current")).toBe("false");
});

test("a chat that can no longer be opened says so", async () => {
  lists = [[CHAT]];
  replies(new Response("{}", { status: 404 }));
  render(<App auth={fakeAuth()} />);

  fireEvent.click(await screen.findByRole("button", { name: "How much holiday?" }));

  await screen.findByText("This chat is no longer available.");
});

test("markup in a saved chat stays plain text", async () => {
  const payload = '<img src=x onerror="alert(1)">';
  lists = [[{ ...CHAT, title: payload }]];
  replies(
    Response.json({
      id: "c1",
      turns: [{ ...SAVED.turns[0], question: payload, answer: payload }],
    }),
  );
  const { container } = render(<App auth={fakeAuth()} />);

  fireEvent.click(await screen.findByRole("button", { name: payload }));
  await screen.findByRole("button", { name: "Annual leave" });

  expect(container.querySelector("img")).toBeNull();
});

test("one person's chats are gone after their sign-in ends", async () => {
  lists = [[CHAT]];
  replies(new Response("{}", { status: 401 }));
  render(<App auth={fakeAuth()} />);

  fireEvent.click(await screen.findByRole("button", { name: "How much holiday?" }));

  await screen.findByRole("button", { name: "Sign in" });
  expect(screen.queryByRole("button", { name: "How much holiday?" })).toBeNull();
});

test.each([
  ["40", "You have asked too many questions. Please try again in a minute."],
  ["3600", "You have asked too many questions. Please try again later."],
])("being over the limit for %s seconds says when to return", async (seconds, message) => {
  replies(new Response("{}", { status: 429, headers: { "Retry-After": seconds } }));
  render(<App auth={fakeAuth()} />);

  await ask("How much holiday?");

  await screen.findByText(message);
});

test("an organisation over its limit is told so, not that the person asked too much", async () => {
  const message =
    "Your organisation has reached its question limit for this month. It resets on 1 January.";
  const body = JSON.stringify({ detail: { code: "question_quota", message } });
  replies(new Response(body, { status: 429, headers: { "Retry-After": "3600" } }));
  render(<App auth={fakeAuth()} />);

  await ask("How much holiday?");

  await screen.findByText(message);
  expect(screen.queryByText(/You have asked too many questions/)).toBeNull();
});

test("only an administrator is offered the documents screen", async () => {
  replies();
  const { unmount } = render(<App auth={fakeAuth()} />);
  await screen.findByLabelText("Your question");
  expect(screen.queryByRole("button", { name: "Documents" })).toBeNull();
  unmount();

  roles = ["employee", "admin"];
  // The screen asks for both lists at once, so they are answered by address.
  vi.stubGlobal("fetch", (url: string) => {
    if (url === "/api/me") return Promise.resolve(Response.json({ roles }));
    const reply = url === "/api/admin/departments" ? ["HR", "IT"] : [];
    return Promise.resolve(Response.json(reply));
  });
  render(<App auth={fakeAuth()} />);

  fireEvent.click(await screen.findByRole("button", { name: "Documents" }));

  await screen.findByRole("button", { name: "Upload" });
  expect(screen.queryByLabelText("Your question")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Chat" }));
  expect(screen.getByLabelText("Your question")).toBeTruthy();
});

test("the chat says that unanswered questions may be read by administrators", async () => {
  render(<App auth={fakeAuth()} />);

  expect(await screen.findByText(/cannot answer may be read by your administrators/)).toBeTruthy();
});

test("an administrator can open the unanswered questions", async () => {
  roles = ["employee", "admin"];
  vi.stubGlobal("fetch", (url: string) => {
    if (url === "/api/me") return Promise.resolve(Response.json({ roles }));
    return Promise.resolve(Response.json([]));
  });
  render(<App auth={fakeAuth()} />);

  fireEvent.click(await screen.findByRole("button", { name: "Unanswered" }));

  expect(await screen.findByText("No unanswered questions.")).toBeTruthy();
  expect(screen.queryByLabelText("Your question")).toBeNull();
});

const RATED = "Administrators may read what you rate.";

function rated(id: string, text: string): Response {
  return stream([
    { type: "conversation", id: "c1" },
    { type: "text", text },
    { type: "done", answered: true, sources: [SOURCE], message_id: id },
  ]);
}

const done = () => new Response(null, { status: 204 });

test("an answer can be rated helpful, and the reader is told who may see it", async () => {
  const fetch = replies(rated("m1", "25 days."), done());
  render(<App auth={fakeAuth()} />);
  await ask("How much holiday?");

  fireEvent.click(await screen.findByRole("button", { name: "Helpful" }));

  await waitFor(() => {
    const helpful = screen.getByRole("button", { name: "Helpful" });
    expect(helpful.getAttribute("aria-pressed")).toBe("true");
  });
  expect(screen.getByText(RATED)).toBeTruthy();
  expect(fetch.mock.calls[1]?.[0]).toBe("/api/answers/m1/feedback");
  expect(fetch.mock.calls[1]?.[1]?.method).toBe("PUT");
  expect(body(fetch.mock.calls[1]?.[1])).toEqual({ rating: 1 });
});

test("a poor rating can be given a comment", async () => {
  const fetch = replies(rated("m1", "25 days."), done(), done());
  render(<App auth={fakeAuth()} />);
  await ask("How much holiday?");

  fireEvent.click(await screen.findByRole("button", { name: "Not helpful" }));
  const box = await screen.findByLabelText("Comment (optional)");
  fireEvent.change(box, { target: { value: "Out of date" } });
  fireEvent.click(screen.getByRole("button", { name: "Send comment" }));

  expect(await screen.findByText("Comment sent.")).toBeTruthy();
  expect(body(fetch.mock.calls[2]?.[1])).toEqual({ rating: -1, comment: "Out of date" });

  // Sending the same rating again would erase the comment.
  fireEvent.click(screen.getByRole("button", { name: "Not helpful" }));
  // A request would only be made after the token is fetched.
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(fetch).toHaveBeenCalledTimes(3);
});

test("a rating saved after another chat is opened does not mark that chat's answer", async () => {
  lists = [[CHAT]];
  let save: (response: Response) => void = () => undefined;
  const slow = new Promise<Response>((resolve) => {
    save = resolve;
  });
  const other = { ...SAVED, turns: [{ ...SAVED.turns[0], id: "m9", rating: null }] };
  const queue = [Promise.resolve(rated("m1", "25 days.")), slow];
  vi.stubGlobal("fetch", (url: string) => {
    if (url === "/api/me") return Promise.resolve(Response.json({ roles }));
    if (url === "/api/conversations") return Promise.resolve(Response.json([CHAT]));
    if (url === "/api/conversations/c1") return Promise.resolve(Response.json(other));
    return queue.shift() ?? Promise.reject(new Error("no reply left"));
  });
  render(<App auth={fakeAuth()} />);
  await ask("How much holiday?");
  fireEvent.click(await screen.findByRole("button", { name: "Helpful" }));
  fireEvent.click(await screen.findByRole("button", { name: "How much holiday?" }));
  await screen.findByText("You get 25 days.");

  save(new Response(null, { status: 204 }));
  await new Promise((resolve) => setTimeout(resolve, 50));

  const helpful = screen.getByRole("button", { name: "Helpful" });
  expect(helpful.getAttribute("aria-pressed")).toBe("false");
});

test("a rating that could not be saved is not shown as given", async () => {
  replies(rated("m1", "25 days."), new Response("{}", { status: 500 }));
  render(<App auth={fakeAuth()} />);
  await ask("How much holiday?");

  fireEvent.click(await screen.findByRole("button", { name: "Helpful" }));

  expect(await screen.findByText("Your rating could not be saved.")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Helpful" }).getAttribute("aria-pressed")).toBe(
    "false",
  );
});

test("a reopened chat shows the rating, and a hidden answer cannot be rated", async () => {
  lists = [[CHAT]];
  const turn = { ...SAVED.turns[0], id: "m1", rating: -1 };
  const hidden = { ...turn, id: "m2", hidden: true, sources: [], rating: null };
  replies(Response.json({ id: "c1", turns: [turn, hidden] }));
  render(<App auth={fakeAuth()} />);

  fireEvent.click(await screen.findByRole("button", { name: "How much holiday?" }));

  const chosen = await screen.findByRole("button", { name: "Not helpful" });
  expect(chosen.getAttribute("aria-pressed")).toBe("true");
  expect(screen.getAllByRole("button", { name: "Helpful" })).toHaveLength(1);
});

test("an administrator can open the ratings", async () => {
  roles = ["employee", "admin"];
  vi.stubGlobal("fetch", (url: string) => {
    if (url === "/api/me") return Promise.resolve(Response.json({ roles }));
    return Promise.resolve(Response.json([]));
  });
  render(<App auth={fakeAuth()} />);

  fireEvent.click(await screen.findByRole("button", { name: "Ratings" }));

  expect(await screen.findByText("No ratings to show.")).toBeTruthy();
});

test("each saved answer offers to ask a person", async () => {
  replies(rated("m1", "25 days."));
  render(<App auth={fakeAuth()} />);

  await ask("How much holiday?");

  expect(await screen.findByRole("button", { name: "Ask a person" })).toBeTruthy();
});

function adminWithChat() {
  roles = ["employee", "admin"];
  vi.stubGlobal("fetch", (url: string) => {
    if (url === "/api/me") return Promise.resolve(Response.json({ roles }));
    if (url === "/api/conversations") return Promise.resolve(Response.json([CHAT]));
    if (url === "/api/conversations/c1") return Promise.resolve(Response.json(SAVED));
    return Promise.resolve(Response.json([]));
  });
}

test("a past chat can be opened from an admin page", async () => {
  adminWithChat();
  render(<App auth={fakeAuth()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Unanswered" }));

  fireEvent.click(await screen.findByRole("button", { name: "How much holiday?" }));

  await screen.findByText("You get 25 days.");
  expect(screen.getByRole("button", { name: "Chat" }).getAttribute("aria-pressed")).toBe("true");
});

test("a new chat can be started from an admin page", async () => {
  adminWithChat();
  render(<App auth={fakeAuth()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Ratings" }));

  fireEvent.click(screen.getByRole("button", { name: "New chat" }));

  expect(screen.getByLabelText("Your question")).toBeTruthy();
});

test("opening a source scrolls to the cited section", async () => {
  const scrolled: Element[] = [];
  Element.prototype.scrollIntoView = function (this: Element) {
    scrolled.push(this);
  };
  replies(answer("25 days."), Response.json(DOCUMENT));
  render(<App auth={fakeAuth()} />);
  await ask("How much holiday?");

  fireEvent.click(await screen.findByRole("button", { name: "Annual leave — Entitlement" }));

  const cited = (await screen.findByText("You get 25 days.")).closest("section");
  await waitFor(() => {
    expect(scrolled).toEqual([cited]);
  });
  Reflect.deleteProperty(Element.prototype, "scrollIntoView");
});

test("the conversation follows the newest answer above the question box", async () => {
  const height = vi.spyOn(Element.prototype, "scrollHeight", "get").mockReturnValue(900);
  const moved = vi.spyOn(Element.prototype, "scrollTop", "set");
  replies(answer("25 days."));
  render(<App auth={fakeAuth()} />);

  await ask("How much holiday?");
  await screen.findByText("25 days.");

  await waitFor(() => {
    expect(moved).toHaveBeenLastCalledWith(900);
  });
  height.mockRestore();
  moved.mockRestore();
});

test.each([
  ["Ask a person", "Send"],
  ["Not helpful", "Send comment"],
])("what %s opens is scrolled into view, above the question box", async (choice, opens) => {
  const scrolled: Element[] = [];
  Element.prototype.scrollIntoView = function (this: Element) {
    scrolled.push(this);
  };
  replies(
    rated("m1", "25 days."),
    choice === "Ask a person"
      ? Response.json({ recipient: "r@x.example", email: "e@x.example", question: "Q", raised: false })
      : done(),
  );
  render(<App auth={fakeAuth()} />);
  await ask("How much holiday?");

  fireEvent.click(await screen.findByRole("button", { name: choice }));

  const button = await screen.findByRole("button", { name: opens });
  await waitFor(() => {
    expect(scrolled).toContain(button);
  });
  Reflect.deleteProperty(Element.prototype, "scrollIntoView");
});

test("a chat that cannot be opened from an admin page says so", async () => {
  roles = ["employee", "admin"];
  vi.stubGlobal("fetch", (url: string) => {
    if (url === "/api/me") return Promise.resolve(Response.json({ roles }));
    if (url === "/api/conversations") return Promise.resolve(Response.json([CHAT]));
    if (url === "/api/conversations/c1") {
      return Promise.resolve(new Response("{}", { status: 404 }));
    }
    return Promise.resolve(Response.json([]));
  });
  render(<App auth={fakeAuth()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Unanswered" }));

  fireEvent.click(await screen.findByRole("button", { name: "How much holiday?" }));

  await screen.findByText("This chat is no longer available.");
});

test("someone who has scrolled up is not dragged down by the rest of the answer", async () => {
  const height = vi.spyOn(Element.prototype, "scrollHeight", "get").mockReturnValue(900);
  const moved = vi.spyOn(Element.prototype, "scrollTop", "set");
  let reply: ReadableStreamDefaultController<Uint8Array> | undefined;
  const send = (event: object) =>
    reply?.enqueue(new TextEncoder().encode(JSON.stringify(event) + "\n"));
  replies(
    new Response(
      new ReadableStream<Uint8Array>({
        start(controller) {
          reply = controller;
        },
      }),
    ),
  );
  const { container } = render(<App auth={fakeAuth()} />);
  await ask("How much holiday?");
  send({ type: "text", text: "You get " });
  await screen.findByText("You get");
  const conversation = container.querySelector(".scroll");
  if (!conversation) throw new Error("no conversation");

  // Scrolled back to the top.
  const top = vi.spyOn(Element.prototype, "scrollTop", "get").mockReturnValue(0);
  fireEvent.scroll(conversation);
  moved.mockClear();
  send({ type: "text", text: "25 days." });
  await screen.findByText("You get 25 days.");

  expect(moved).not.toHaveBeenCalled();
  top.mockRestore();
  height.mockRestore();
  moved.mockRestore();
});

test("closing a source returns the keyboard to where it was opened", async () => {
  replies(answer("25 days."), Response.json(DOCUMENT));
  render(<App auth={fakeAuth()} />);
  await ask("How much holiday?");
  const source = await screen.findByRole("button", { name: "Annual leave — Entitlement" });
  fireEvent.click(source);
  await screen.findByText("Five days carry over.");

  fireEvent.click(screen.getByRole("button", { name: "Close" }));

  await waitFor(() => {
    expect(document.activeElement).toBe(source);
  });
});

test("on an admin page no chat is marked as the one on screen", async () => {
  adminWithChat();
  render(<App auth={fakeAuth()} />);
  const chat = await screen.findByRole("button", { name: "How much holiday?" });
  fireEvent.click(chat);
  await screen.findByText("You get 25 days.");
  expect(chat.getAttribute("aria-current")).toBe("true");

  fireEvent.click(await screen.findByRole("button", { name: "Ratings" }));

  expect(chat.getAttribute("aria-current")).toBe("false");
});
