import { useEffect, useRef, useState } from "react";

import { ApiError, ratedAnswers, type RatedAnswer } from "./api";

// Questions, answers and comments are rendered as plain text.

export function Ratings({
  token,
  onEnded,
}: {
  token: () => Promise<string>;
  onEnded: () => void;
}) {
  const [includeGood, setIncludeGood] = useState(false);
  const [ratings, setRatings] = useState<RatedAnswer[]>();
  const [message, setMessage] = useState("");
  const ended = useRef(onEnded);
  useEffect(() => {
    ended.current = onEnded;
  });

  useEffect(() => {
    // A reply for the other choice must not replace this one.
    let current = true;
    token()
      .then((t) => ratedAnswers(t, includeGood))
      .then(
        (listed) => {
          if (!current) return;
          setRatings(listed);
          setMessage("");
        },
        (error: unknown) => {
          if (!current) return;
          const status = error instanceof ApiError ? error.status : 0;
          if (status === 401) ended.current();
          else if (status === 403) setMessage("You are not an administrator.");
          else setMessage("Something went wrong. Please try again.");
        },
      );
    return () => {
      current = false;
    };
  }, [token, includeGood]);

  return (
    <>
      <label className="check">
        <input
          type="checkbox"
          checked={includeGood}
          onChange={(event) => {
            setIncludeGood(event.target.checked);
          }}
        />
        Show helpful ratings too
      </label>
      {message && <p role="alert">{message}</p>}
      {!ratings && !message && <p>Loading…</p>}
      {ratings?.length === 0 && <p>No ratings to show.</p>}
      <ul aria-label="Ratings" className="list">
        {ratings?.map((rated) => (
          <li key={rated.id}>
            <p className="question">{rated.question}</p>
            <p className="answer">
              {rated.answer ??
                "The answer text is not shown: it cites a document your departments do not allow, or one that has been deleted."}
            </p>
            {rated.documents.length > 0 && <p>Cites: {rated.documents.join(", ")}</p>}
            <p>
              {rated.rating === 1 ? "Helpful" : "Not helpful"},{" "}
              {new Date(rated.rated_at).toLocaleString()}
            </p>
            {rated.comment && <p>Comment: {rated.comment}</p>}
          </li>
        ))}
      </ul>
    </>
  );
}
