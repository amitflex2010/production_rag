import { useCallback, useEffect, useRef, useState, type SyntheticEvent } from "react";

import {
  ApiError,
  deleteDocument,
  departments as listDepartments,
  managedDocuments,
  replaceFile,
  setDepartments,
  upload,
  type ManagedDocument,
} from "./api";

// Titles, departments and errors are rendered as plain text.

const REFRESH_MS = 3000;

function failure(error: unknown): string {
  if (error instanceof ApiError && error.quota) return error.quota;
  const status = error instanceof ApiError ? error.status : 0;
  const messages: Record<number, string> = {
    403: "You are not an administrator.",
    404: "This document no longer exists.",
    409: "Your organisation is not set up yet.",
    413: "Files are limited to 20 MB.",
    415: "Only PDF, Word (.docx) and text files can be uploaded.",
    422: "Check that the file is not empty and the title is at most 200 characters.",
  };
  return messages[status] ?? "Something went wrong. Please try again.";
}

function statusText({ status, error, in_use }: ManagedDocument): string {
  if (status === "failed") {
    return in_use
      ? `The new file failed: ${error ?? "unknown reason"}. The previous one is still in use.`
      : `Failed: ${error ?? "unknown reason"}`;
  }
  if (status === "ready") return "Ready";
  const waiting = status === "processing" ? "Processing" : "Queued";
  return in_use ? `${waiting}. The previous file is still in use.` : waiting;
}

function Choices({
  all,
  chosen,
  onChange,
}: {
  all: string[];
  chosen: string[];
  onChange: (codes: string[]) => void;
}) {
  return (
    <fieldset>
      <legend>Departments</legend>
      {all.map((code) => (
        <label key={code}>
          <input
            type="checkbox"
            checked={chosen.includes(code)}
            onChange={(event) => {
              onChange(
                event.target.checked ? [...chosen, code] : chosen.filter((c) => c !== code),
              );
            }}
          />
          {code}
        </label>
      ))}
    </fieldset>
  );
}

export function Documents({
  token,
  onEnded,
}: {
  token: () => Promise<string>;
  onEnded: () => void;
}) {
  const [documents, setDocuments] = useState<ManagedDocument[]>();
  const [all, setAll] = useState<string[]>([]);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [file, setFile] = useState<File>();
  const [title, setTitle] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const [editing, setEditing] = useState<{ id: string; codes: string[] }>();
  const [deleting, setDeleting] = useState<string>();
  const fileInput = useRef<HTMLInputElement>(null);
  // An older reply must not undo a newer one.
  const latest = useRef(0);
  const ended = useRef(onEnded);
  useEffect(() => {
    ended.current = onEnded;
  });

  const report = useCallback((error: unknown) => {
    if (error instanceof ApiError && error.status === 401) ended.current();
    else setMessage(failure(error));
  }, []);

  const refresh = useCallback(async () => {
    const mine = ++latest.current;
    try {
      const listed = await managedDocuments(await token());
      if (mine === latest.current) setDocuments(listed);
    } catch (error) {
      report(error);
      // A new array, so that the refresh below is tried again.
      if (mine === latest.current) setDocuments((old) => old && [...old]);
    }
  }, [token, report]);

  useEffect(() => {
    token().then(listDepartments).then(setAll, report);
    void Promise.resolve().then(refresh);
  }, [token, report, refresh]);

  useEffect(() => {
    const working = documents?.some((d) => d.status === "queued" || d.status === "processing");
    if (!working) return;
    const timer = setTimeout(() => void refresh(), REFRESH_MS);
    return () => {
      clearTimeout(timer);
    };
  }, [documents, refresh]);

  /** Makes one change, then shows the list as it now is. */
  async function change(action: (token: string) => Promise<void>): Promise<boolean> {
    setBusy(true);
    setMessage("");
    let done = false;
    try {
      await action(await token());
      done = true;
    } catch (error) {
      report(error);
    }
    await refresh();
    setBusy(false);
    return done;
  }

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    if (!file || busy) return;
    const form = new FormData();
    form.append("file", file);
    if (title.trim()) form.append("title", title.trim());
    for (const code of chosen) form.append("departments", code);
    if (await change((t) => upload(t, form))) {
      setFile(undefined);
      setTitle("");
      setChosen([]);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  return (
    <>
      {message && <p role="alert">{message}</p>}

      <p className="note">PDF, Word or text, up to 20 MB</p>
      <form
        className="panel upload"
        aria-label="Upload a document"
        onSubmit={(event) => {
          void submit(event);
        }}
      >
        <label>
          File
          <input
            ref={fileInput}
            type="file"
            accept=".pdf,.docx,.txt,.md"
            required
            onChange={(event) => {
              setFile(event.target.files?.[0]);
            }}
          />
        </label>
        <label>
          Title (optional)
          <input
            value={title}
            maxLength={200}
            onChange={(event) => {
              setTitle(event.target.value);
            }}
          />
        </label>
        <Choices all={all} chosen={chosen} onChange={setChosen} />
        {chosen.length === 0 && <p>No department chosen: nobody will get answers from this.</p>}
        <button type="submit" className="primary" disabled={busy}>
          Upload
        </button>
      </form>

      {!documents && !message && <p>Loading…</p>}
      {documents?.length === 0 && <p>No documents yet.</p>}
      <ul aria-label="Documents" className="list documents">
        {documents?.map((document) => (
          <li key={document.id}>
            <h3>{document.title}</h3>
            <p className={`status ${document.status ?? ""}`}>{statusText(document)}</p>
            <p className="departments">
              {document.departments.length > 0
                ? `Departments: ${document.departments.join(", ")}`
                : "No department: not used in answers"}
            </p>
            {editing?.id === document.id ? (
              <div className="tools">
                <Choices
                  all={all}
                  chosen={editing.codes}
                  onChange={(codes) => {
                    setEditing({ id: document.id, codes });
                  }}
                />
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setEditing(undefined);
                    void change((t) => setDepartments(t, document.id, editing.codes));
                  }}
                >
                  Save
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setEditing(undefined);
                  }}
                >
                  Cancel
                </button>
              </div>
            ) : deleting === document.id ? (
              <div className="tools">
                <p>
                  This cannot be undone. Saved answers that cite this document will be hidden.
                </p>
                <button
                  type="button"
                  className="danger"
                  disabled={busy}
                  onClick={() => {
                    setDeleting(undefined);
                    void change((t) => deleteDocument(t, document.id));
                  }}
                >
                  Delete permanently
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setDeleting(undefined);
                  }}
                >
                  Cancel
                </button>
              </div>
            ) : (
              <div className="tools">
                <button
                  type="button"
                  onClick={() => {
                    setEditing({ id: document.id, codes: document.departments });
                  }}
                >
                  Change departments
                </button>
                <button
                  type="button"
                  className="danger-quiet"
                  onClick={() => {
                    setDeleting(document.id);
                  }}
                >
                  Delete
                </button>
                <label className="pick">
                  Replace file
                  <input
                    type="file"
                    accept=".pdf,.docx,.txt,.md"
                    disabled={busy}
                    onChange={(event) => {
                      const replacement = event.target.files?.[0];
                      // Emptied, so that choosing the same file again is noticed.
                      event.target.value = "";
                      if (replacement) {
                        void change((t) => replaceFile(t, document.id, replacement));
                      }
                    }}
                  />
                </label>
              </div>
            )}
          </li>
        ))}
      </ul>
    </>
  );
}
