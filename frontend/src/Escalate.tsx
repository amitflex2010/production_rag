import { useState } from "react";

import { ApiError, escalate, escalationPreview, type Escalation } from "./api";
import { reveal } from "./reveal";

/** Asks a person about one of the reader's own answers, after showing what will be sent. */
export function Escalate({
  answerId,
  token,
  onEnded,
}: {
  answerId: string;
  token: () => Promise<string>;
  onEnded: () => void;
}) {
  const [preview, setPreview] = useState<Escalation>();
  const [status, setStatus] = useState("");
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);

  async function attempt(action: (token: string) => Promise<void>) {
    setBusy(true);
    setStatus("");
    try {
      await action(await token());
    } catch (error) {
      const code = error instanceof ApiError ? error.status : 0;
      if (code === 401) onEnded();
      else if (code === 404) setStatus("This answer is no longer available.");
      else if (code === 409) setStatus("Asking a person is not set up for your account.");
      else setStatus("Something went wrong. Please try again.");
    }
    setBusy(false);
  }

  if (sent) {
    return <p role="status">Your request is saved and will be emailed to your support team.</p>;
  }

  return (
    <div className="group">
      {!preview && (
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            void attempt(async (t) => {
              setPreview(await escalationPreview(t, answerId));
            });
          }}
        >
          Ask a person
        </button>
      )}
      {preview?.raised && <p>You have already asked for help with this answer.</p>}
      {preview && !preview.raised && (
        <>
          <p>
            This will be sent to {preview.recipient}, with your email address {preview.email} and
            this question:
          </p>
          <blockquote>{preview.question}</blockquote>
          <button
            ref={reveal}
            type="button"
            className="primary"
            disabled={busy}
            onClick={() => {
              void attempt(async (t) => {
                await escalate(t, answerId);
                setSent(true);
              });
            }}
          >
            Send
          </button>
          <button
            type="button"
            onClick={() => {
              setPreview(undefined);
              setStatus("");
            }}
          >
            Cancel
          </button>
        </>
      )}
      {status && <p role="status">{status}</p>}
    </div>
  );
}
