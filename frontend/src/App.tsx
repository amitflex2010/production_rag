import { useCallback, useEffect, useRef, useState, type SyntheticEvent } from "react";

import {
  ApiError,
  ask,
  chats,
  chatTurns,
  documentText,
  roles,
  type Chat,
  type DocumentText,
  type Rating,
  type Source,
} from "./api";
import type { Auth, Session } from "./auth";
import { Documents } from "./Documents";
import { Escalate } from "./Escalate";
import { Feedback } from "./Feedback";
import { Ratings } from "./Ratings";
import { Unanswered } from "./Unanswered";

// Everything from the API is rendered as plain text: no Markdown, no HTML, no links.

interface Exchange {
  id: number;
  question: string;
  answer: string;
  sources: Source[];
  state: "waiting" | "done" | "failed";
  error?: string;
  /** Set once the answer is saved and may be rated. */
  answerId?: string;
  rating?: Rating;
}

interface Opened {
  source: Source;
  document?: DocumentText;
  error?: string;
}

const ENDED = "Your sign-in has ended. Please sign in again.";

const VIEWS = { chat: "Chat", documents: "Documents", unanswered: "Unanswered", ratings: "Ratings" };
type View = keyof typeof VIEWS;

function label(source: Source): string {
  const page = source.page === null ? "" : `, page ${String(source.page)}`;
  return `${source.title}${source.heading ? ` — ${source.heading}` : ""}${page}`;
}

function failure(error: unknown): string {
  if (error instanceof ApiError && error.quota) return error.quota;
  if (error instanceof ApiError && error.status === 429) {
    const when = error.retryAfter > 60 ? "later" : "in a minute";
    return `You have asked too many questions. Please try again ${when}.`;
  }
  if (error instanceof ApiError && error.status === 503) {
    return "Answers are temporarily unavailable. Please try again.";
  }
  if (error instanceof ApiError && error.status === 422) {
    return "Please ask a shorter question.";
  }
  return "Something went wrong. Please try again.";
}

export function App({ auth }: { auth: Auth }) {
  const [session, setSession] = useState<Session | null>();
  const [notice, setNotice] = useState("");
  const [question, setQuestion] = useState("");
  const [exchanges, setExchanges] = useState<Exchange[]>([]);
  const [opened, setOpened] = useState<Opened>();
  const [past, setPast] = useState<Chat[]>([]);
  // The saved chat on screen; none until the first question of a new one is answered.
  const [chat, setChat] = useState<string>();
  const [chatError, setChatError] = useState("");
  const [loading, setLoading] = useState(false);
  const [admin, setAdmin] = useState(false);
  const [view, setView] = useState<View>("chat");
  const busy = loading || exchanges.some((exchange) => exchange.state === "waiting");
  const openedHeading = useRef<HTMLHeadingElement>(null);
  const panel = useRef<HTMLElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  // False once the reader scrolls up, so an arriving answer does not pull them back down.
  const following = useRef(true);
  // The source button that opened the panel, and whether Close was just used.
  const opener = useRef<HTMLButtonElement>(null);
  const closed = useRef(false);
  const openedSource = opened?.source;
  const openedDocument = opened?.document;
  const latest = exchanges.at(-1);
  // Changes when the conversation grows, not when an earlier answer is rated.
  const grown = `${String(exchanges.length)}:${String(latest?.answer.length)}:${latest?.state ?? ""}`;

  // Tells a screen reader that the document opened.
  useEffect(() => {
    openedHeading.current?.focus();
    // After the render, as the chat may be hidden behind the panel until then.
    if (!openedSource && closed.current) opener.current?.focus();
    closed.current = false;
  }, [openedSource]);

  useEffect(() => {
    const cited = panel.current?.querySelector('section[aria-current="true"]');
    if (cited && "scrollIntoView" in cited) cited.scrollIntoView({ block: "start" });
  }, [openedDocument]);

  // The question box stays put, so the newest answer is brought to it.
  useEffect(() => {
    if (scroller.current && following.current) {
      scroller.current.scrollTop = scroller.current.scrollHeight;
    }
  }, [grown, view]);

  useEffect(() => {
    auth.start().then(setSession, () => {
      setNotice("Sign-in did not complete. Please try again.");
      setSession(null);
    });
  }, [auth]);

  // Whatever one person saw must not be there for the next.
  const end = useCallback((message: string) => {
    setPast([]);
    setAdmin(false);
    setView("chat");
    setChat(undefined);
    setChatError("");
    setExchanges([]);
    setOpened(undefined);
    setQuestion("");
    setNotice(message);
    setSession(null);
  }, []);

  const token = useCallback(async (): Promise<string> => {
    const current = await auth.session();
    if (!current) throw new ApiError(401);
    return current.token;
  }, [auth]);

  const refresh = useCallback(async () => {
    try {
      setPast(await chats(await token()));
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) end(ENDED);
      else setChatError("Your past chats could not be loaded.");
    }
  }, [token, end]);

  const signedIn = Boolean(session);
  // Only decides what is offered: the API checks the role on every request.
  useEffect(() => {
    if (!signedIn) return;
    token()
      .then(roles)
      .then(
        (mine) => {
          setAdmin(mine.includes("admin"));
        },
        (error: unknown) => {
          if (error instanceof ApiError && error.status === 401) end(ENDED);
        },
      );
  }, [signedIn, token, end]);

  useEffect(() => {
    if (signedIn) void refresh();
  }, [signedIn, refresh]);

  function show(id: string | undefined, shown: Exchange[]) {
    following.current = true;
    setView("chat");
    setChat(id);
    setExchanges(shown);
    setOpened(undefined);
    setChatError("");
  }

  async function reopen(id: string) {
    // At once, so that a failure is reported where it can be seen.
    setView("chat");
    setChatError("");
    setLoading(true);
    try {
      const turns = await chatTurns(await token(), id);
      show(
        id,
        turns.map((turn, index) => ({
          id: index,
          question: turn.question,
          answer: turn.answer,
          sources: turn.sources.map((s) => ({ ...s, heading: null, page: null, saved: true })),
          state: "done",
          answerId: turn.hidden ? undefined : turn.id,
          rating: turn.rating ?? undefined,
        })),
      );
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) end(ENDED);
      else {
        const gone = error instanceof ApiError && error.status === 404;
        setChatError(gone ? "This chat is no longer available." : failure(error));
      }
    } finally {
      setLoading(false);
    }
  }

  function change(id: number, update: (exchange: Exchange) => Partial<Exchange>) {
    setExchanges((all) => all.map((e) => (e.id === id ? { ...e, ...update(e) } : e)));
  }

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    const asked = question.trim();
    if (!asked || busy) return;
    const id = exchanges.length;
    setQuestion("");
    setChatError("");
    following.current = true;
    let started: string | undefined;
    setExchanges([
      ...exchanges,
      { id, question: asked, answer: "", sources: [], state: "waiting" },
    ]);
    try {
      const outcome = await ask(
        await token(),
        asked,
        chat,
        (conversation) => {
          if (!chat) started = conversation;
          setChat(conversation);
        },
        (text) => {
          change(id, (e) => ({ answer: e.answer + text }));
        },
      );
      change(id, () => ({
        state: "done",
        sources: outcome.sources,
        answerId: outcome.answerId,
      }));
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) end(ENDED);
      else change(id, () => ({ state: "failed", answer: "", error: failure(error) }));
    }
    // It was saved, even if the reply then broke off.
    if (started) void refresh();
  }

  async function open(source: Source) {
    // Already open: the effect below will not run again.
    openedHeading.current?.focus();
    setOpened({ source });
    try {
      const document = await documentText(await token(), source.document_id);
      setOpened({ source, document });
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        end(ENDED);
        return;
      }
      const gone = error instanceof ApiError && error.status === 404;
      setOpened({ source, error: gone ? "This document is no longer available." : failure(error) });
    }
  }

  function signOutOrIn() {
    return (
      <>
        <h1>Helpdesk assistant</h1>
        {notice && <p role="alert">{notice}</p>}
        {session === null && (
          <button
            type="button"
            className="primary"
            onClick={() => {
              void auth.signIn().catch(() => {
                setNotice("Sign-in is not available. Please try again.");
              });
            }}
          >
            Sign in
          </button>
        )}
      </>
    );
  }

  if (!session) return <main className="gate">{signOutOrIn()}</main>;

  const ended = () => {
    end(ENDED);
  };

  return (
    <div className="app">
      <div className="side">
        <h1>Helpdesk assistant</h1>
        <nav aria-label="Chats" className="chats">
          <button
            type="button"
            className="primary"
            disabled={busy}
            onClick={() => {
              show(undefined, []);
            }}
          >
            New chat
          </button>
          {past.length > 0 && (
            <>
              <h2>Your chats</h2>
              <ul>
                {past.map((saved) => (
                  <li key={saved.id}>
                    <button
                      type="button"
                      className="item"
                      disabled={busy}
                      aria-current={view === "chat" && saved.id === chat}
                      onClick={() => {
                        void reopen(saved.id);
                      }}
                    >
                      {saved.title}
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </nav>
        {admin && (
          <nav aria-label="Admin" className="pages">
            <h2>Admin</h2>
            {(Object.keys(VIEWS) as View[]).map((name) => (
              <button
                key={name}
                type="button"
                className="item"
                aria-pressed={view === name}
                onClick={() => {
                  setView(name);
                }}
              >
                {VIEWS[name]}
              </button>
            ))}
          </nav>
        )}
        <p className="me">
          <span>{session.name}</span>
          <button
            type="button"
            className="quiet"
            onClick={() => {
              void auth.signOut();
            }}
          >
            Sign out
          </button>
        </p>
      </div>

      <main>
        {view !== "chat" && (
          <div className="page">
            <div className="column">
              <h2 className="title">{VIEWS[view]}</h2>
              {view === "documents" && <Documents token={token} onEnded={ended} />}
              {view === "unanswered" && <Unanswered token={token} onEnded={ended} />}
              {view === "ratings" && <Ratings token={token} onEnded={ended} />}
            </div>
          </div>
        )}

        {view === "chat" && (
          <div className={opened ? "chat split" : "chat"}>
            <div className="talk">
              <div
                className="scroll"
                ref={scroller}
                onScroll={(event) => {
                  const { scrollHeight, scrollTop, clientHeight } = event.currentTarget;
                  following.current = scrollHeight - scrollTop - clientHeight < 80;
                }}
              >
                <div className="column">
                  {exchanges.length === 0 && !loading && (
                    <p className="empty">Ask about a company policy</p>
                  )}
                  <ol aria-live="polite">
                    {exchanges.map((exchange) => (
                      <li key={exchange.id}>
                        <p className="question">{exchange.question}</p>
                        {exchange.state === "waiting" && !exchange.answer && (
                          <p className="waiting">Searching…</p>
                        )}
                        {exchange.answer && <p className="answer">{exchange.answer}</p>}
                        {exchange.error && <p role="alert">{exchange.error}</p>}
                        {exchange.sources.length > 0 && (
                          <ul aria-label="Sources" className="sources">
                            {exchange.sources.map((source, index) => (
                              <li key={label(source) + source.document_id}>
                                <button
                                  type="button"
                                  aria-current={source === openedSource}
                                  onClick={(event) => {
                                    opener.current = event.currentTarget;
                                    void open(source);
                                  }}
                                >
                                  <span className="number" aria-hidden="true">
                                    {index + 1}
                                  </span>
                                  {label(source)}
                                </button>
                              </li>
                            ))}
                          </ul>
                        )}
                        {exchange.answerId && (
                          <div className="actions">
                            <Feedback
                              key={exchange.answerId}
                              answerId={exchange.answerId}
                              given={exchange.rating}
                              token={token}
                              onRated={(rating) => {
                                // By answer, not position: another chat may be open by now.
                                setExchanges((all) =>
                                  all.map((e) =>
                                    e.answerId === exchange.answerId ? { ...e, rating } : e,
                                  ),
                                );
                              }}
                              onEnded={ended}
                            />
                            <Escalate
                              key={`escalate-${exchange.answerId}`}
                              answerId={exchange.answerId}
                              token={token}
                              onEnded={ended}
                            />
                          </div>
                        )}
                      </li>
                    ))}
                  </ol>
                </div>
              </div>

              <div className="composer">
                <div className="column">
                  {chatError && <p role="alert">{chatError}</p>}
                  <form
                    onSubmit={(event) => {
                      void submit(event);
                    }}
                  >
                    <label htmlFor="question" className="hidden">
                      Your question
                    </label>
                    <input
                      id="question"
                      value={question}
                      maxLength={1000}
                      autoComplete="off"
                      placeholder="Ask about a company policy"
                      onChange={(event) => {
                        setQuestion(event.target.value);
                      }}
                    />
                    <button type="submit" className="primary" disabled={busy}>
                      Ask
                    </button>
                  </form>
                  <p className="note">
                    Questions the assistant cannot answer may be read by your administrators.
                  </p>
                </div>
              </div>
            </div>

            {opened && (
              <aside aria-label="Source document" className="doc" ref={panel}>
                <div className="doc-head">
                  <h2 ref={openedHeading} tabIndex={-1}>
                    {opened.document?.title ?? opened.source.title}
                  </h2>
                  <button
                    type="button"
                    className="quiet"
                    onClick={() => {
                      closed.current = true;
                      setOpened(undefined);
                    }}
                  >
                    Close
                  </button>
                </div>
                {opened.error && <p role="alert">{opened.error}</p>}
                {!opened.document && !opened.error && <p>Opening…</p>}
                {opened.document?.sections.map((section, index) => (
                  <section
                    key={index}
                    aria-current={
                      !opened.source.saved &&
                      section.heading === opened.source.heading &&
                      (opened.source.page === null || section.page === opened.source.page)
                    }
                  >
                    {section.heading && <h3>{section.heading}</h3>}
                    <p>{section.text}</p>
                  </section>
                ))}
              </aside>
            )}
          </div>
        )}
      </main>
    </div>
  );
}
