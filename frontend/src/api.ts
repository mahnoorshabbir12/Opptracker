export interface AuthUser {
  id: string;
  email: string;
  name: string;
  role: "owner" | "user" | "demo";
}

export interface Profile {
  id: string;
  degree: string;
  semester: number;
  cgpa: number | null;
  nationality: string;
  skills: string[];
  interests: string[];
  target_countries: string[];
  documents_ready: string[];
  calendar_id: string | null;
  email_verified: boolean;
  is_owner: boolean;
  can_enable_reminders: boolean;
  reminders_disabled_reason: string | null;
  email_reminders_enabled: boolean;
  reminder_email: string | null;
  updated_at?: string | null;
}

export interface SearchRunStatus {
  status: string;
  cooldown_seconds: number;
  daily_searches_used: number;
  daily_searches_limit: number;
  global_daily_searches_used: number;
  global_daily_searches_limit: number;
  run: {
    id: string;
    trigger: string;
    status: string;
    searches_used: number;
    started_at: string;
    finished_at: string | null;
    found: number;
    added: number;
    errors: string[];
  } | null;
}

export interface DocumentItem {
  id: string;
  doc_type: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  issued_date: string | null;
  is_readable: boolean;
  read_error: string | null;
  updated_at?: string | null;
}

export type ApplicationStage =
  | "not_started"
  | "preparing"
  | "submitted"
  | "interview"
  | "decision_received";

export interface Opportunity {
  id: string;
  url: string;
  title: string;
  type: string;
  deadline: string | null;
  days_left: number | null;
  eligibility: Record<string, unknown>;
  required_docs: string[];
  missing_docs: string[];
  unreadable_docs: string[];
  expired_docs: string[];
  fit: number | null;
  score: number | null;
  urgency: string | null;
  status: "new" | "needs_review" | "accepted" | "skipped" | "closed";
  is_favorite: boolean;
  application_stage: ApplicationStage;
  notes: string;
  preparation_seconds: number;
  preparation_started_at: string | null;
  source_checked_at: string | null;
  updated_at?: string | null;
}

export interface ProposedEvent {
  summary: string;
  date: string;
  offset_days: number;
  description?: string;
}

export interface ActionItem {
  id: string;
  opportunity_id: string;
  opportunity_title?: string | null;
  opportunity_url?: string | null;
  proposed_events: ProposedEvent[];
  note: string;
  state: "pending" | "approved" | "edited" | "rejected";
  thread_id?: string | null;
  calendar_event_ids: string[];
  updated_at?: string | null;
}

export interface AdminAccount {
  id: string;
  email: string;
  name: string;
  role: "owner" | "user" | "demo";
  is_active: boolean;
  calendar_id: string | null;
}

async function apiRequest<T>(path: string, options: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  });

  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const body = (await res.json()) as { detail?: string; error?: string };
      message = body.detail || body.error || message;
    } catch {
      // keep default message
    }
    throw new Error(message);
  }

  const json = (await res.json()) as { data: T };
  return json.data;
}

export const api = {
  authStatus: () => apiRequest<{ authenticated: boolean; user?: AuthUser | null }>("/api/auth-status"),
  login: (email: string, password: string) =>
    apiRequest<{ authenticated: boolean; user?: AuthUser }>("/api/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  logout: () => apiRequest<{ authenticated: boolean }>("/api/logout", { method: "POST" }),

  getProfile: () => apiRequest<Profile>("/api/profile"),
  updateProfile: (payload: Omit<Profile, "id" | "updated_at" | "is_owner" | "email_verified" | "can_enable_reminders" | "reminders_disabled_reason">) =>
    apiRequest<Profile>("/api/profile", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  listOpportunities: () =>
    apiRequest<{ items: Opportunity[]; last_run_at: string | null }>("/api/opportunities"),
  addOpportunity: (payload: { url?: string; text?: string }) =>
    apiRequest<Opportunity>("/api/opportunities", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  patchOpportunity: (
    id: string,
    payload: {
      status?: Opportunity["status"];
      deadline?: string;
      clear_deadline?: boolean;
      is_favorite?: boolean;
      application_stage?: ApplicationStage;
      notes?: string;
      preparation_seconds?: number;
    }
  ) =>
    apiRequest<Opportunity>(`/api/opportunities/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  startPreparation: (id: string) =>
    apiRequest<Opportunity>(`/api/opportunities/${id}/preparation/start`, { method: "POST" }),
  stopPreparation: (id: string) =>
    apiRequest<Opportunity>(`/api/opportunities/${id}/preparation/stop`, { method: "POST" }),

  listActions: () => apiRequest<{ items: ActionItem[] }>("/api/actions"),
  decideAction: (
    id: string,
    payload: { decision: "approve" | "edit" | "reject"; note?: string }
  ) =>
    apiRequest<ActionItem>(`/api/actions/${id}/decision`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  searchNow: () =>
    apiRequest<{ run_id: string; status: string; trigger: string }>("/api/search-now", {
      method: "POST",
    }),
  searchNowStatus: () => apiRequest<SearchRunStatus>("/api/search-now/status"),

  listDocuments: () => apiRequest<{ items: DocumentItem[] }>("/api/documents"),
  uploadDocument: async (formData: FormData): Promise<DocumentItem> => {
    const res = await fetch("/api/documents", {
      method: "POST",
      credentials: "include",
      body: formData,
    });
    if (!res.ok) {
      let message = `Upload failed (${res.status})`;
      try {
        const body = (await res.json()) as { detail?: string };
        message = body.detail || message;
      } catch {
        // ignore
      }
      throw new Error(message);
    }
    const json = (await res.json()) as { data: DocumentItem };
    return json.data;
  },
  replaceDocument: async (id: string, file: File): Promise<DocumentItem> => {
    const formData = new FormData();
    formData.append("file", file);
    const res = await fetch(`/api/documents/${id}`, {
      method: "PUT",
      credentials: "include",
      body: formData,
    });
    if (!res.ok) {
      let message = `Replace failed (${res.status})`;
      try {
        const body = (await res.json()) as { detail?: string };
        message = body.detail || message;
      } catch {
        // keep default message
      }
      throw new Error(message);
    }
    const json = (await res.json()) as { data: DocumentItem };
    return json.data;
  },
  deleteDocument: (id: string) =>
    apiRequest<{ deleted: boolean; id: string }>(`/api/documents/${id}`, {
      method: "DELETE",
    }),

  listAccounts: () => apiRequest<{ items: AdminAccount[] }>("/api/admin/accounts"),
  createAccount: (payload: {
    email: string;
    name?: string;
    password: string;
    calendar_id?: string | null;
  }) =>
    apiRequest<AdminAccount>("/api/admin/accounts", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  assignCalendar: (userId: string, calendarId: string | null) =>
    apiRequest<{ user_id: string; calendar_id: string | null }>(
      `/api/admin/accounts/${userId}/calendar`,
      {
        method: "PUT",
        body: JSON.stringify({ calendar_id: calendarId }),
      }
    ),
};
