import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, resolveQuestion, unansweredQuestions, type UnansweredQuestion } from "./api";

// Questions are rendered as plain text.

export function Unanswered({
  token,
  onEnded,
}: {
  token: () => Promise<string>;
  onEnded: () => void;
}) {
  const [questions, setQuestions] = useState<UnansweredQuestion[]>();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const ended = useRef(onEnded);
  useEffect(() => {
    ended.current = onEnded;
  });

  const report = useCallback((error: unknown) => {
    if (error instanceof ApiError && error.status === 401) ended.current();
    else if (error instanceof ApiError && error.status === 403) {
      setMessage("You are not an administrator.");
    } else setMessage("Something went wrong. Please try again.");
  }, []);

  const load = useCallback(async () => {
    try {
      setQuestions(await unansweredQuestions(await token()));
    } catch (error) {
      report(error);
    }
  }, [token, report]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function resolve(id: string) {
    setBusy(true);
    setMessage("");
    try {
      await resolveQuestion(await token(), id);
    } catch (error) {
      report(error);
    }
    await load();
    setBusy(false);
  }

  return (
    <>
      {message && <p role="alert">{message}</p>}
      {!questions && !message && <p>Loading…</p>}
      {questions?.length === 0 && <p>No unanswered questions.</p>}
      <ul aria-label="Unanswered questions" className="list">
        {questions?.map((asked) => (
          <li key={asked.id}>
            <p>{asked.question}</p>
            <p>Asked {new Date(asked.asked_at).toLocaleString()}</p>
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                void resolve(asked.id);
              }}
            >
              Mark resolved
            </button>
          </li>
        ))}
      </ul>
    </>
  );
}
