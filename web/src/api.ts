export type UiProfile = {
  city: string;
  address: string;
  diet: string;
  avoid: string[];
  budget: number;
  // Set only when the diner shared a location. Otherwise the server uses a city point.
  lat?: number;
  lng?: number;
  // The server found the area of the typed address on the map.
  mapped?: boolean;
};

export type ApiProfile = {
  city: string;
  address: string;
  diet: string;
  allergens: string[];
  budget?: number | null;
  lat: number;
  lng: number;
  location_source: string;
};

export type ApiSession = {
  token: string;
  conversationId: string;
  revision: number;
  authMode?: "eval" | "account";
  csrfToken?: string;
};

export type AuthSessionResponse = {
  authenticated: boolean;
  auth_mode: "account" | "none";
  auth0_enabled: boolean;
  password_enabled?: boolean;
  eval_enabled: boolean;
  onboarding_complete: boolean;
  csrf_token?: string;
  user?: {
    email?: string | null;
    subject: string;
    revision: number;
    profile: ApiProfile;
  };
  mcp_grant?: {
    connected: boolean;
    scopes: string[];
    resource: string;
    expires_in_seconds: number;
  } | null;
};

export type CartLineApi = {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
  allergens: string[];
  veg_type: string;
  spice_level: number;
  blockers: string[];
};

export type CartSnapshotApi = {
  cart_id: string;
  version: number;
  restaurant_id: string | null;
  restaurant_name: string | null;
  lines: CartLineApi[];
  total: number;
  eta_minutes: number | null;
  effective_cap: number | null;
  blockers: string[];
  // max_total is set when a limit was given in chat for this order.
  constraints?: { max_total?: number };
};

export type PreviewApi = {
  lines: CartLineApi[];
  fees: number;
  total: number;
  eta_minutes: number;
  destination_summary: string;
  restaurant_name: string;
  stage: string;
  expires_at: string;
  version: number;
};

export type OrderReceiptApi = {
  order_id: string;
  restaurant_id?: string;
  restaurant_name: string;
  status: string;
  total: number;
  fees?: number;
  eta_minutes?: number;
  placed_at: string;
  can_cancel?: boolean;
  cancel_deadline?: string;
  destination_summary?: string;
  lines: CartLineApi[];
};

export type MemorySnapshotApi = {
  enabled: boolean;
  facts: Array<{
    scope: string;
    attribute: string;
    value: string;
    polarity?: string;
    statement?: string;
    revision: number;
  }>;
  episodes: Array<{
    summary: string;
    outcome: string;
    ended_at: string;
    order_id?: string | null;
  }>;
};

export type TraceEventApi = {
  type: string;
  turn_id?: string;
  trace_seq?: number;
  occurred_at?: string;
  duration_ms?: number;
  text?: string;
  provider?: string;
  model?: string;
  tool?: string;
  outcome?: string;
  code?: string;
  stages_ms?: Record<string, number>;
  facts?: number;
  episodes?: number;
  turns?: number;
  round?: number;
  jobs?: string[];
  [key: string]: unknown;
};

export type ChatResponseApi = {
  kind: string;
  text: string;
  turn_id: string;
  conversation_id: string;
  status: string;
  code?: string;
  review_ref?: string;
  total?: number;
  has_more?: boolean;
  swapping?: boolean;
  pending?: boolean;
  suggestions?: Array<{
    dish_id: string;
    name: string;
    restaurant_name?: string;
    price?: number;
    spice_level?: number;
    eta_minutes?: number;
  }>;
  dish?: Record<string, unknown>;
  cart?: CartSnapshotApi;
  preview?: PreviewApi;
  receipt?: OrderReceiptApi;
  preferences?: string[];
  episodes?: Array<Record<string, unknown>>;
  carts?: Array<Record<string, unknown>>;
  orders?: string[];
  operation_ref?: string;
};

const DIET_TO_API: Record<string, string> = {
  Vegetarian: "veg",
  Jain: "jain",
  Eggetarian: "eggetarian",
  "Non-vegetarian": "nonveg",
};

const DIET_FROM_API: Record<string, string> = {
  veg: "Vegetarian",
  jain: "Jain",
  eggetarian: "Eggetarian",
  nonveg: "Non-vegetarian",
};

export function toApiDiet(diet: string): string {
  return DIET_TO_API[diet] || "veg";
}

export function fromApiDiet(diet: string): string {
  return DIET_FROM_API[diet] || "Vegetarian";
}

export function fromApiProfile(p: ApiProfile, budget = 500): UiProfile {
  return {
    city: p.city,
    address: p.address,
    diet: fromApiDiet(p.diet),
    avoid: p.allergens,
    budget: p.budget ?? budget,
    // A city estimate also has coordinates. Keeping them would pass it off as the diner's.
    ...(p.location_source === "manual" ? { lat: p.lat, lng: p.lng } : {}),
    mapped: p.location_source === "address",
  };
}

let _csrfToken = "";

export function setApiCsrf(token?: string) {
  _csrfToken = token || "";
}

function authHeaders(token: string, extra?: Record<string, string>) {
  const out: Record<string, string> = { ...(extra || {}) };
  if (token) out.Authorization = `Bearer ${token}`;
  else if (_csrfToken) out["X-CSRF-Token"] = _csrfToken;
  return out;
}

async function jsonRequest<T>(
  url: string,
  opts: RequestInit = {},
): Promise<T> {
  const resp = await fetch(url, { credentials: "include", ...opts });
  const text = await resp.text();
  const data = text ? JSON.parse(text) : {};
  if (!resp.ok) {
    const err = new Error(data.message || data.code || `HTTP ${resp.status}`) as Error & {
      status?: number;
      code?: string;
      data?: Record<string, unknown>;
    };
    err.status = resp.status;
    err.code = data.code;
    err.data = data;
    throw err;
  }
  return data as T;
}

export async function transcribeApi(token: string, audio: Blob, signal: AbortSignal) {
  const out = await jsonRequest<{ text: string }>("/api/transcribe", {
    method: "POST",
    headers: authHeaders(token, { "Content-Type": audio.type }),
    body: audio,
    signal,
  });
  return out.text;
}

// A sleeping hosted database can take several seconds to answer the first time.
export async function serverReady(): Promise<boolean> {
  try {
    const resp = await fetch("/readyz", { signal: AbortSignal.timeout(12000) });
    return resp.ok;
  } catch {
    return false;
  }
}

export async function createEvalSession(profile: UiProfile): Promise<{
  token: string;
  conversationId: string;
  revision: number;
  profile: UiProfile;
}> {
  const tok = await jsonRequest<{ token: string }>("/api/eval/token", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      city: profile.city,
      diet: toApiDiet(profile.diet),
      allergens: profile.avoid,
      budget: profile.budget || 500,
    }),
  });
  let profRes = await jsonRequest<{
    profile: ApiProfile & { revision: number };
  }>("/api/profile", {
    headers: authHeaders(tok.token),
  });
  if (
    profile.lat !== undefined ||
    (profile.address &&
      profile.address !== profRes.profile.address &&
      !profile.address.endsWith(" demo address"))
  ) {
    profRes = await saveProfileApi(tok.token, profile, profRes.profile.revision);
  }
  const conv = await jsonRequest<{ conversation_id: string }>(
    "/api/conversations",
    {
      method: "POST",
      headers: authHeaders(tok.token, { "Content-Type": "application/json" }),
      body: JSON.stringify({}),
    },
  );
  return {
    token: tok.token,
    conversationId: conv.conversation_id,
    revision: profRes.profile.revision,
    profile: fromApiProfile(profRes.profile, profile.budget),
  };
}

export async function saveProfileApi(
  token: string,
  profile: UiProfile,
  expectedRevision: number,
) {
  return jsonRequest<{
    profile: ApiProfile & { revision: number };
    cart_blockers: string[];
  }>("/api/profile", {
    method: "PUT",
    headers: authHeaders(token, { "Content-Type": "application/json" }),
    body: JSON.stringify({
      city: profile.city,
      address: profile.address || `${profile.city} demo address`,
      diet: toApiDiet(profile.diet),
      allergens: profile.avoid,
      allergens_acknowledged: profile.avoid.length === 0,
      budget: profile.budget || 500,
      ...(profile.lat === undefined
        ? { location_source: "demo" }
        : { location_source: "manual", lat: profile.lat, lng: profile.lng }),
      expected_revision: expectedRevision,
    }),
  });
}

export async function createConversationApi(token: string) {
  return jsonRequest<{ conversation_id: string }>("/api/conversations", {
    method: "POST",
    headers: authHeaders(token, { "Content-Type": "application/json" }),
    body: JSON.stringify({}),
  });
}

export async function listConversationsApi(token: string) {
  return jsonRequest<
    Array<{ conversation_id: string; created_at: string; updated_at: string }>
  >("/api/conversations", {
    headers: authHeaders(token),
  });
}

export async function getConversationTurnsApi(token: string, cid: string) {
  return jsonRequest<
    Array<{
      seq: number;
      turn_id: string;
      input: string;
      output: ChatResponseApi | null;
      status: string;
    }>
  >(`/api/conversations/${cid}`, {
    headers: authHeaders(token),
  });
}

export async function getActivityApi(token: string, cid: string) {
  return jsonRequest<TraceEventApi[]>(
    `/api/conversations/${cid}/activity?limit=100`,
    {
      headers: authHeaders(token),
    },
  );
}

export async function stopTurnApi(token: string, cid: string, tid: string) {
  return jsonRequest<{ stop_requested: boolean }>(
    `/api/conversations/${cid}/turns/${tid}/stop`,
    {
      method: "POST",
      headers: authHeaders(token),
    },
  );
}

export async function streamChatApi(
  token: string,
  body: {
    conversation_id: string;
    turn_id: string;
    message?: string;
    action?: Record<string, unknown>;
  },
  onEvent: (ev: TraceEventApi) => void,
  onText: (piece: string) => void,
): Promise<ChatResponseApi> {
  const resp = await fetch("/api/chat", {
    method: "POST",
    credentials: "include",
    headers: authHeaders(token, {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    }),
    body: JSON.stringify(body),
  });
  if (!resp.ok || !resp.body) {
    const data = await resp.json().catch(() => ({}));
    const err = new Error(data.message || `HTTP ${resp.status}`) as Error & {
      status?: number;
      code?: string;
    };
    err.status = resp.status;
    err.code = data.code;
    throw err;
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let donePayload: ChatResponseApi | null = null;
  let revealBy = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) !== -1) {
      const chunk = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      for (const line of chunk.split("\n")) {
        if (!line.startsWith("data: ")) continue;
        const payload = JSON.parse(line.slice(6));
        if (payload.type === "text_delta") {
          onText(payload.text);
          // The pieces can land together. Pause so they can be read, for a second at most.
          // Hidden tabs slow timers down, so they get the text at once.
          revealBy ||= Date.now() + 1000;
          if (!document.hidden && Date.now() < revealBy)
            await new Promise((done) => setTimeout(done, 30));
        } else if ("type" in payload) {
          onEvent(payload as TraceEventApi);
        } else {
          donePayload = payload as ChatResponseApi;
        }
      }
    }
  }
  if (!donePayload) {
    throw new Error("Stream ended without a final response");
  }
  return donePayload;
}

export async function getCartApi(token: string) {
  return jsonRequest<CartSnapshotApi>("/api/cart", {
    headers: authHeaders(token),
  });
}

export async function editCartApi(
  token: string,
  payload: Record<string, unknown>,
) {
  return jsonRequest<CartSnapshotApi>("/api/cart/items", {
    method: "POST",
    headers: authHeaders(token, { "Content-Type": "application/json" }),
    body: JSON.stringify(payload),
  });
}

export async function getMemoryApi(token: string) {
  return jsonRequest<MemorySnapshotApi>("/api/memory", {
    headers: authHeaders(token),
  });
}

export async function setMemoryApi(token: string, enabled: boolean) {
  return jsonRequest<{ enabled: boolean }>("/api/memory", {
    method: "PUT",
    headers: authHeaders(token, { "Content-Type": "application/json" }),
    body: JSON.stringify({ enabled }),
  });
}

export async function eraseMemoryApi(token: string) {
  return jsonRequest<{ deleted: boolean }>("/api/memory?confirmed=true", {
    method: "DELETE",
    headers: authHeaders(token),
  });
}

export async function listOrdersApi(token: string) {
  return jsonRequest<{ items: OrderReceiptApi[] }>("/api/orders", {
    headers: authHeaders(token),
  });
}

export async function getOrderApi(token: string, orderId: string) {
  return jsonRequest<OrderReceiptApi>(`/api/orders/${orderId}`, {
    headers: authHeaders(token),
  });
}

export async function cancelOrderApi(token: string, orderId: string) {
  return jsonRequest<OrderReceiptApi>(`/api/orders/${orderId}/cancel`, {
    method: "POST",
    headers: authHeaders(token, { "Content-Type": "application/json" }),
    body: JSON.stringify({ request_id: crypto.randomUUID() }),
  });
}


export async function getAuthSessionApi(): Promise<AuthSessionResponse | null> {
  try {
    const resp = await fetch("/api/auth/session", { credentials: "include" });
    if (!resp.ok) return null;
    return (await resp.json()) as AuthSessionResponse;
  } catch {
    return null;
  }
}

export async function passwordAuthApi(
  mode: "signup" | "password",
  email: string,
  password: string,
) {
  return jsonRequest<{ signed_in: boolean; confirmation_required?: boolean }>(
    `/api/auth/${mode}`,
    {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    },
  );
}

export async function logoutAuthApi() {
  return jsonRequest<{ logged_out: boolean }>("/api/auth/logout", {
    method: "POST",
    headers: authHeaders(""),
  });
}

export async function getAuthGrantsApi() {
  return jsonRequest<{
    connected: boolean;
    scopes: string[];
    resource: string;
    expires_in_seconds: number;
  }>("/api/auth/grants", {
    headers: authHeaders(""),
  });
}

export async function disconnectAuthGrantApi() {
  return jsonRequest<{ connected: boolean }>("/api/auth/disconnect", {
    method: "POST",
    headers: authHeaders(""),
  });
}

export async function getTurnStatusApi(token: string, cid: string, tid: string) {
  return jsonRequest<{
    turn_id: string;
    status: string;
    output: ChatResponseApi | null;
  }>(`/api/conversations/${cid}/turns/${tid}`, {
    headers: authHeaders(token),
  });
}

export async function getOperationApi(token: string, requestId: string) {
  return jsonRequest<{
    status: string;
    action: string;
    order_id?: string | null;
  }>(`/api/operations/${requestId}`, {
    headers: authHeaders(token),
  });
}
