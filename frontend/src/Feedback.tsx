import { useState, type SyntheticEvent } from "react";

import { ApiError, rateAnswer, type Rating } from "./api";
import { reveal } from "./reveal";

/** Rating one of the reader's own answers. */
export function Feedback({
  answerId,
  given,
  token,
  onRated,
  onEnded,
}: {
  answerId: string;
  given: Rating | undefined;
  token: () => Promise<string>;
  onRated: (rating: Rating) => void;
  onEnded: () => void;
}) {
  const [comment, setComment] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);

  async function send(rating: Rating, text?: string) {
    setBusy(true);
    setStatus("");
    try {
      await rateAnswer(await token(), answerId, rating, text);
      onRated(rating);
      if (text) setStatus("Comment sent.");
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) onEnded();
      else setStatus("Your rating could not be saved.");
    }
    setBusy(false);
  }

  function submit(event: SyntheticEvent) {
    event.preventDefault();
    if (comment.trim()) void send(-1, comment.trim());
  }

  return (
    <div className="group">
      {([1, -1] as const).map((rating) => (
        <button
          key={rating}
          type="button"
          disabled={busy}
          aria-pressed={given === rating}
          onClick={() => {
            // Sending the same one again would erase the comment.
            if (given !== rating) void send(rating);
          }}
        >
          {rating === 1 ? "Helpful" : "Not helpful"}
        </button>
      ))}
      <small>Administrators may read what you rate.</small>
      {given === -1 && (
        <form onSubmit={submit}>
          <label>
            Comment (optional)
            <input
              value={comment}
              maxLength={500}
              onChange={(event) => {
                setComment(event.target.value);
              }}
            />
          </label>
          <button ref={reveal} type="submit" disabled={busy}>
            Send comment
          </button>
        </form>
      )}
      {status && <p role="status">{status}</p>}
    </div>
  );
}
