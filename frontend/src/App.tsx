import { useEffect, useRef, useState, type SyntheticEvent } from "react";

import { ApiError, ask, documentText, type DocumentText, type Source } from "./api";
import type { Auth, Session } from "./auth";

// Everything from the API is rendered as plain text: no Markdown, no HTML, no links.

interface Exchange {
  id: number;
  question: string;
  answer: string;
  sources: Source[];
  state: "waiting" | "done" | "failed";
  error?: string;
}

interface Opened {
  source: Source;
  document?: DocumentText;
  error?: string;
}

const ENDED = "Your sign-in has ended. Please sign in again.";

function label(source: Source): string {
  const page = source.page === null ? "" : `, page ${String(source.page)}`;
  return `${source.title}${source.heading ? ` — ${source.heading}` : ""}${page}`;
}

function failure(error: unknown): string {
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
  const busy = exchanges.some((exchange) => exchange.state === "waiting");
  const openedHeading = useRef<HTMLHeadingElement>(null);
  const openedSource = opened?.source;

  // The document opens below the answers, possibly out of sight.
  useEffect(() => {
    openedHeading.current?.focus();
  }, [openedSource]);

  useEffect(() => {
    auth.start().then(setSession, () => {
      setNotice("Sign-in did not complete. Please try again.");
      setSession(null);
    });
  }, [auth]);

  // Whatever one person saw must not be there for the next.
  function end(message: string) {
    setExchanges([]);
    setOpened(undefined);
    setQuestion("");
    setNotice(message);
    setSession(null);
  }

  async function token(): Promise<string> {
    const current = await auth.session();
    if (!current) throw new ApiError(401);
    return current.token;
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
    setExchanges([
      ...exchanges,
      { id, question: asked, answer: "", sources: [], state: "waiting" },
    ]);
    try {
      const outcome = await ask(await token(), asked, (text) => {
        change(id, (e) => ({ answer: e.answer + text }));
      });
      change(id, () => ({ state: "done", sources: outcome.sources }));
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) end(ENDED);
      else change(id, () => ({ state: "failed", answer: "", error: failure(error) }));
    }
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

  return (
    <main>
      <header>
        <h1>Helpdesk assistant</h1>
        {session && (
          <p>
            {session.name}{" "}
            <button
              type="button"
              onClick={() => {
                void auth.signOut();
              }}
            >
              Sign out
            </button>
          </p>
        )}
      </header>

      {notice && <p role="alert">{notice}</p>}

      {session === null && (
        <button
          type="button"
          onClick={() => {
            void auth.signIn().catch(() => {
              setNotice("Sign-in is not available. Please try again.");
            });
          }}
        >
          Sign in
        </button>
      )}

      {session && (
        <>
          <ol aria-live="polite">
            {exchanges.map((exchange) => (
              <li key={exchange.id}>
                <p className="question">{exchange.question}</p>
                {exchange.state === "waiting" && !exchange.answer && <p>Searching…</p>}
                {exchange.answer && <p className="answer">{exchange.answer}</p>}
                {exchange.error && <p role="alert">{exchange.error}</p>}
                {exchange.sources.length > 0 && (
                  <ul aria-label="Sources">
                    {exchange.sources.map((source) => (
                      <li key={label(source) + source.document_id}>
                        <button
                          type="button"
                          onClick={() => {
                            void open(source);
                          }}
                        >
                          {label(source)}
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ol>

          <form
            onSubmit={(event) => {
              void submit(event);
            }}
          >
            <label htmlFor="question">Your question</label>
            <input
              id="question"
              value={question}
              maxLength={1000}
              autoComplete="off"
              onChange={(event) => {
                setQuestion(event.target.value);
              }}
            />
            <button type="submit" disabled={busy}>
              Ask
            </button>
          </form>

          {opened && (
            <aside aria-label="Source document">
              <h2 ref={openedHeading} tabIndex={-1}>
                {opened.document?.title ?? opened.source.title}
              </h2>
              <button
                type="button"
                onClick={() => {
                  setOpened(undefined);
                }}
              >
                Close
              </button>
              {opened.error && <p role="alert">{opened.error}</p>}
              {!opened.document && !opened.error && <p>Opening…</p>}
              {opened.document?.sections.map((section, index) => (
                <section
                  key={index}
                  aria-current={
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
        </>
      )}
    </main>
  );
}
