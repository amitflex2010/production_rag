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
  question: string;
  answer: string;
  sources: { document_id: string; title: string }[];
}

export interface DocumentText {
  id: string;
  title: string;
  sections: { heading: string | null; page: number | null; text: string }[];
}

export interface Outcome {
  answered: boolean;
  sources: Source[];
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    /** Seconds, when the server said how long to wait. */
    readonly retryAfter = 0,
  ) {
    super(`Request failed (${String(status)})`);
  }
}

type Event =
  | { type: "conversation"; id: string }
  | { type: "text"; text: string }
  | ({ type: "done" } & Outcome);

async function request(token: string, path: string, body?: object): Promise<Response> {
  const headers: Record<string, string> = { Authorization: `Bearer ${token}` };
  const init: RequestInit = { headers };
  if (body) {
    headers["Content-Type"] = "application/json";
    init.method = "POST";
    init.body = JSON.stringify(body);
  }
  const response = await fetch(`/api${path}`, init);
  if (!response.ok) {
    throw new ApiError(response.status, Number(response.headers.get("Retry-After")));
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
    question,
    conversation_id: conversation,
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
      if (event.type === "done") return { answered: event.answered, sources: event.sources };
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
