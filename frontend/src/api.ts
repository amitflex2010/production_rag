export interface Source {
  document_id: string;
  title: string;
  heading: string | null;
  page: number | null;
  /** From a saved chat, which keeps the document but not the section. */
  saved?: boolean;
}

export interface Chat {
  id: string;
  title: string;
  created_at: string;
}

export interface Turn {
  id: string;
  rating: Rating | null;
  hidden: boolean;
  question: string;
  answer: string;
  sources: { document_id: string; title: string }[];
}

export interface DocumentText {
  id: string;
  title: string;
  sections: { heading: string | null; page: number | null; text: string }[];
}

export type Rating = 1 | -1;

export interface Outcome {
  /** Of the saved answer, for rating it. */
  answerId: string;
  answered: boolean;
  sources: Source[];
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    /** Seconds, when the server said how long to wait. */
    readonly retryAfter = 0,
    /** What to tell the user when the organisation, not the person, is over a limit. */
    readonly quota?: string,
  ) {
    super(`Request failed (${String(status)})`);
  }
}

type Event =
  | { type: "conversation"; id: string }
  | { type: "text"; text: string }
  | { type: "done"; answered: boolean; sources: Source[]; message_id: string };

async function quotaMessage(response: Response): Promise<string | undefined> {
  const body = (await response.json().catch(() => null)) as {
    detail?: { code?: string; message?: string };
  } | null;
  return body?.detail?.code?.endsWith("_quota") ? body.detail.message : undefined;
}

async function request(
  token: string,
  path: string,
  { method, body }: { method?: string; body?: object } = {},
): Promise<Response> {
  const headers: Record<string, string> = { Authorization: `Bearer ${token}` };
  const init: RequestInit = { headers, method: method ?? (body ? "POST" : "GET") };
  // A form sets its own content type, with the boundary in it.
  if (body instanceof FormData) init.body = body;
  else if (body) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const response = await fetch(`/api${path}`, init);
  if (!response.ok) {
    const retryAfter = Number(response.headers.get("Retry-After"));
    const quota = response.status === 429 ? await quotaMessage(response) : undefined;
    throw new ApiError(response.status, retryAfter, quota);
  }
  return response;
}

/** Reads one JSON object per line. EventSource cannot send the token, so this uses fetch. */
export async function ask(
  token: string,
  question: string,
  conversation: string | undefined,
  onConversation: (id: string) => void,
  onText: (text: string) => void,
): Promise<Outcome> {
  const response = await request(token, "/questions/stream", {
    body: { question, conversation_id: conversation },
  });
  if (!response.body) throw new Error("No reply");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let pending = "";
  for (;;) {
    const { done, value } = await reader.read();
    pending += decoder.decode(value, { stream: !done });
    const lines = pending.split("\n");
    pending = lines.pop() ?? "";
    for (const line of lines) {
      const event = JSON.parse(line) as Event;
      if (event.type === "done") {
        return { answerId: event.message_id, answered: event.answered, sources: event.sources };
      }
      if (event.type === "conversation") onConversation(event.id);
      else onText(event.text);
    }
    // Without the last line the answer may be only part of one.
    if (done) throw new Error("The reply broke off");
  }
}

export async function documentText(token: string, id: string): Promise<DocumentText> {
  const response = await request(token, `/documents/${encodeURIComponent(id)}/text`);
  return (await response.json()) as DocumentText;
}

export async function chats(token: string): Promise<Chat[]> {
  const response = await request(token, "/conversations");
  return (await response.json()) as Chat[];
}

export async function chatTurns(token: string, id: string): Promise<Turn[]> {
  const response = await request(token, `/conversations/${encodeURIComponent(id)}`);
  return ((await response.json()) as { turns: Turn[] }).turns;
}

export interface ManagedDocument {
  id: string;
  title: string;
  departments: string[];
  /** Of the newest file. */
  status: "queued" | "processing" | "ready" | "failed" | null;
  error: string | null;
  /** A file is being used in answers; a newer one may still be processing or have failed. */
  in_use: boolean;
}

const documentPath = (id: string) => `/admin/documents/${encodeURIComponent(id)}`;

export async function roles(token: string): Promise<string[]> {
  const response = await request(token, "/me");
  return ((await response.json()) as { roles: string[] }).roles;
}

export async function departments(token: string): Promise<string[]> {
  const response = await request(token, "/admin/departments");
  return (await response.json()) as string[];
}

export async function managedDocuments(token: string): Promise<ManagedDocument[]> {
  const response = await request(token, "/admin/documents");
  return (await response.json()) as ManagedDocument[];
}

export async function upload(token: string, form: FormData): Promise<void> {
  await request(token, "/admin/documents", { body: form });
}

export async function replaceFile(token: string, id: string, file: File): Promise<void> {
  const form = new FormData();
  form.append("file", file);
  await request(token, `${documentPath(id)}/versions`, { body: form });
}

export async function setDepartments(token: string, id: string, codes: string[]): Promise<void> {
  const body = { departments: codes };
  await request(token, `${documentPath(id)}/departments`, { method: "PUT", body });
}

export async function deleteDocument(token: string, id: string): Promise<void> {
  await request(token, documentPath(id), { method: "DELETE" });
}

export interface UnansweredQuestion {
  id: string;
  question: string;
  asked_at: string;
}

export async function unansweredQuestions(token: string): Promise<UnansweredQuestion[]> {
  const response = await request(token, "/admin/questions");
  return (await response.json()) as UnansweredQuestion[];
}

export async function resolveQuestion(token: string, id: string): Promise<void> {
  const path = `/admin/questions/${encodeURIComponent(id)}/resolve`;
  await request(token, path, { method: "POST" });
}

export async function rateAnswer(
  token: string,
  id: string,
  rating: Rating,
  comment?: string,
): Promise<void> {
  const path = `/answers/${encodeURIComponent(id)}/feedback`;
  await request(token, path, { method: "PUT", body: { rating, comment } });
}

export interface RatedAnswer {
  id: string;
  question: string;
  /** Null when this administrator may not read it. */
  answer: string | null;
  documents: string[];
  rating: Rating;
  comment: string | null;
  rated_at: string;
}

export async function ratedAnswers(token: string, includeGood: boolean): Promise<RatedAnswer[]> {
  const query = includeGood ? "?include_good=true" : "";
  const response = await request(token, `/admin/ratings${query}`);
  return (await response.json()) as RatedAnswer[];
}

export interface Escalation {
  question: string;
  email: string;
  recipient: string;
  /** Someone was already asked about this answer. */
  raised: boolean;
}

const escalationPath = (id: string) => `/answers/${encodeURIComponent(id)}/escalation`;

export async function escalationPreview(token: string, id: string): Promise<Escalation> {
  const response = await request(token, escalationPath(id));
  return (await response.json()) as Escalation;
}

export async function escalate(token: string, id: string): Promise<void> {
  await request(token, escalationPath(id), { method: "POST" });
}
