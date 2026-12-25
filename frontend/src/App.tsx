import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { ActionItem, DocumentItem, Opportunity, Profile, SearchRunStatus, api } from "./api";

type AuthState = "loading" | "unauthenticated" | "authenticated";
type Tab = "shortlist" | "approvals" | "add" | "profile";

function csvToList(value: string): string[] {
  return value
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

function formatLastRun(iso: string | null): string {
  if (!iso) return "No daily run yet";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Unknown";
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function DaysBadge({ daysLeft }: { daysLeft: number | null }) {
  if (daysLeft === null) {
    return (
      <div className="flex h-16 w-16 shrink-0 flex-col items-center justify-center rounded-xl bg-amber-50 text-amber-700">
        <span className="text-xl font-bold leading-none">?</span>
        <span className="mt-1 text-[10px] font-medium uppercase tracking-wide">TBD</span>
      </div>
    );
  }
  const urgent = daysLeft <= 7 && daysLeft >= 0;
  const closed = daysLeft < 0;
  const tone = closed
    ? "bg-slate-100 text-slate-500"
    : urgent
      ? "bg-blue-600 text-white"
      : "bg-blue-50 text-blue-700";

  return (
    <div className={`flex h-16 w-16 shrink-0 flex-col items-center justify-center rounded-xl ${tone}`}>
      <span className="text-2xl font-bold leading-none">{closed ? "—" : daysLeft}</span>
      <span className="mt-1 text-[10px] font-medium uppercase tracking-wide">
        {closed ? "closed" : daysLeft === 1 ? "day" : "days"}
      </span>
    </div>
  );
}

export default function App() {
  const [authState, setAuthState] = useState<AuthState>("loading");
  const [password, setPassword] = useState("");
  const [loginError, setLoginError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const [tab, setTab] = useState<Tab>("shortlist");
  const [opportunities, setOpportunities] = useState<Opportunity[]>([]);
  const [lastRunAt, setLastRunAt] = useState<string | null>(null);
  const [actions, setActions] = useState<ActionItem[]>([]);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  // Add listing state
  const [listingUrl, setListingUrl] = useState("");
  const [listingText, setListingText] = useState("");
  const [adding, setAdding] = useState(false);

  // Profile form state
  const [degree, setDegree] = useState("");
  const [semester, setSemester] = useState("5");
  const [cgpa, setCgpa] = useState("");
  const [nationality, setNationality] = useState("");
  const [skillsText, setSkillsText] = useState("");
  const [interestsText, setInterestsText] = useState("");
  const [countriesText, setCountriesText] = useState("");
  const [docsText, setDocsText] = useState("");
  const [emailRemindersEnabled, setEmailRemindersEnabled] = useState(false);
  const [reminderEmail, setReminderEmail] = useState("");
  const [savingProfile, setSavingProfile] = useState(false);

  // v2: Search now state
  const [searchStatus, setSearchStatus] = useState<SearchRunStatus | null>(null);
  const [startingSearch, setStartingSearch] = useState(false);

  // v2: Documents state
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [docType, setDocType] = useState("cv");
  const [docIssuedDate, setDocIssuedDate] = useState("");
  const [docFile, setDocFile] = useState<File | null>(null);
  const [uploadingDoc, setUploadingDoc] = useState(false);

  // Deadline edit state
  const [editingDeadlineId, setEditingDeadlineId] = useState<string | null>(null);
  const [deadlineDraft, setDeadlineDraft] = useState("");

  // Approval note draft state
  const [noteDrafts, setNoteDrafts] = useState<Record<string, string>>({});
  const [showClosed, setShowClosed] = useState(false);

  const flash = (kind: "ok" | "err", text: string) => {
    setBanner({ kind, text });
    window.setTimeout(() => setBanner(null), 4000);
  };

  const loadAllData = useCallback(async () => {
    try {
      const [oppData, profData] = await Promise.all([
        api.listOpportunities(),
        api.getProfile(),
      ]);
      setOpportunities(oppData.items);
      setLastRunAt(oppData.last_run_at);
      setProfile(profData);
      setDegree(profData.degree);
      setSemester(String(profData.semester));
      setCgpa(profData.cgpa === null ? "" : String(profData.cgpa));
      setNationality(profData.nationality);
      setSkillsText(profData.skills.join(", "));
      setInterestsText(profData.interests.join(", "));
      setCountriesText(profData.target_countries.join(", "));
      setDocsText(profData.documents_ready.join(", "));
      setEmailRemindersEnabled(Boolean(profData.email_reminders_enabled));
      setReminderEmail(profData.reminder_email ?? "");
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Failed to load data");
    }

    api
      .searchNowStatus()
      .then((res) => setSearchStatus(res))
      .catch(() => {});

    api
      .listDocuments()
      .then((res) => setDocuments(res.items))
      .catch(() => {});

    try {
      const actionData = await api.listActions();
      setActions(actionData.items);
      setNoteDrafts((prev) => {
        const next = { ...prev };
        for (const item of actionData.items) {
          if (!(item.id in next)) next[item.id] = item.note;
        }
        return next;
      });
    } catch {
      // Actions route arrives in Day 8; keep UI resilient.
    }
  }, []);

  useEffect(() => {
    api
      .authStatus()
      .then((res) => {
        setAuthState(res.authenticated ? "authenticated" : "unauthenticated");
      })
      .catch(() => setAuthState("unauthenticated"));
  }, []);

  useEffect(() => {
    if (authState === "authenticated") {
      loadAllData();
    }
  }, [authState, loadAllData]);

  const grouped = useMemo(() => {
    const needsReview = opportunities.filter((o) => o.status === "needs_review");
    const active = opportunities.filter((o) => o.status === "new" || o.status === "accepted");
    const skipped = opportunities.filter((o) => o.status === "skipped");
    const closed = opportunities.filter((o) => o.status === "closed");
    return { needsReview, active, skipped, closed };
  }, [opportunities]);

  const pendingApprovals = actions.filter((a) => a.state === "pending").length;

  async function handleLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoginError(null);
    setSubmitting(true);
    try {
      await api.login(password);
      setPassword("");
      setAuthState("authenticated");
    } catch (err) {
      setLoginError(err instanceof Error ? err.message : "Incorrect password");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleLogout() {
    await api.logout();
    setAuthState("unauthenticated");
  }

  async function handleStatusChange(opp: Opportunity, status: Opportunity["status"]) {
    try {
      const updated = await api.patchOpportunity(opp.id, { status });
      setOpportunities((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      flash("ok", `Marked "${opp.title}" as ${status}.`);
      // Refresh actions in case accepting queued a calendar approval proposal.
      api
        .listActions()
        .then((res) => setActions(res.items))
        .catch(() => {});
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Update failed");
    }
  }

  async function handleSaveDeadline(oppId: string) {
    if (!deadlineDraft) return;
    try {
      const updated = await api.patchOpportunity(oppId, { deadline: deadlineDraft });
      setOpportunities((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      setEditingDeadlineId(null);
      setDeadlineDraft("");
      flash("ok", "Deadline updated and score recalculated.");
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Failed to update deadline");
    }
  }

  async function handleAddListing(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!listingUrl.trim() && !listingText.trim()) {
      flash("err", "Paste a link or listing text first.");
      return;
    }
    setAdding(true);
    try {
      const created = await api.addOpportunity({
        url: listingUrl.trim() || undefined,
        text: listingText.trim() || undefined,
      });
      setOpportunities((prev) => [created, ...prev]);
      setListingUrl("");
      setListingText("");
      setTab("shortlist");
      flash("ok", `Saved "${created.title}".`);
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Could not add listing");
    } finally {
      setAdding(false);
    }
  }

  async function handleSaveProfile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSavingProfile(true);
    try {
      const saved = await api.updateProfile({
        degree: degree.trim(),
        semester: Number(semester) || 1,
        cgpa: cgpa.trim() === "" ? null : Number(cgpa),
        nationality: nationality.trim(),
        skills: csvToList(skillsText),
        interests: csvToList(interestsText),
        target_countries: csvToList(countriesText),
        documents_ready: csvToList(docsText),
        email_reminders_enabled: emailRemindersEnabled,
        reminder_email: reminderEmail.trim() || null,
      });
      setProfile(saved);
      flash("ok", "Profile saved.");
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Could not save profile");
    } finally {
      setSavingProfile(false);
    }
  }

  async function handleSearchNow() {
    setStartingSearch(true);
    try {
      await api.searchNow();
      flash("ok", "Search started in the background.");
      const st = await api.searchNowStatus();
      setSearchStatus(st);
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Could not start search");
    } finally {
      setStartingSearch(false);
    }
  }

  async function handleUploadDocument(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!docFile) {
      flash("err", "Choose a PDF file first.");
      return;
    }
    setUploadingDoc(true);
    try {
      const fd = new FormData();
      fd.append("file", docFile);
      fd.append("doc_type", docType);
      if (docIssuedDate) fd.append("issued_date", docIssuedDate);
      const uploaded = await api.uploadDocument(fd);
      setDocuments((prev) => [uploaded, ...prev]);
      setDocFile(null);
      setDocIssuedDate("");
      flash(
        uploaded.is_readable ? "ok" : "err",
        uploaded.is_readable
          ? `Uploaded ${uploaded.filename}.`
          : `Uploaded with warning: ${uploaded.read_error || "unreadable PDF"}`
      );
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploadingDoc(false);
    }
  }

  async function handleDeleteDocument(id: string) {
    try {
      await api.deleteDocument(id);
      setDocuments((prev) => prev.filter((d) => d.id !== id));
      flash("ok", "Document deleted.");
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Delete failed");
    }
  }

  async function handleDecision(action: ActionItem, decision: "approve" | "edit" | "reject") {
    try {
      const updated = await api.decideAction(action.id, {
        decision,
        note: noteDrafts[action.id] ?? action.note,
      });
      setActions((prev) => prev.map((a) => (a.id === updated.id ? updated : a)));
      flash(
        "ok",
        decision === "reject"
          ? "Action rejected. No calendar events created."
          : "Approved! Calendar events synced."
      );
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Decision failed");
    }
  }

  if (authState === "loading") {
    return (
      <main className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
        <p className="text-sm font-medium text-slate-500">Checking session…</p>
      </main>
    );
  }

  if (authState === "unauthenticated") {
    return (
      <main className="flex min-h-screen items-center justify-center bg-gradient-to-b from-blue-50 to-white px-4 py-10">
        <section className="w-full max-w-sm rounded-2xl border border-blue-100 bg-white p-6 shadow-sm sm:p-8">
          <div className="mb-6">
            <p className="text-xs font-semibold uppercase tracking-widest text-blue-600">
              OppTracker
            </p>
            <h1 className="mt-1 text-2xl font-bold tracking-tight text-slate-900">Sign in</h1>
            <p className="mt-1 text-sm text-slate-500">
              Enter your password to view your shortlist and approvals.
            </p>
          </div>
          <form onSubmit={handleLogin} className="space-y-4">
            <div>
              <label htmlFor="password" className="mb-1.5 block text-sm font-medium text-slate-700">
                Password
              </label>
              <input
                id="password"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm text-slate-900 outline-none focus:border-blue-600 focus:ring-2 focus:ring-blue-100"
                placeholder="Enter app password"
              />
            </div>
            {loginError && (
              <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">
                {loginError}
              </p>
            )}
            <button
              type="submit"
              disabled={submitting}
              className="w-full rounded-lg bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-blue-700 disabled:opacity-60"
            >
              {submitting ? "Signing in…" : "Unlock OppTracker"}
            </button>
          </form>
        </section>
      </main>
    );
  }

  const renderOpportunityCard = (opp: Opportunity) => (
    <article
      key={opp.id}
      className="flex flex-col gap-4 rounded-2xl border border-blue-100 bg-white p-4 shadow-xs sm:flex-row sm:items-start sm:justify-between"
    >
      <div className="flex min-w-0 gap-4">
        <DaysBadge daysLeft={opp.days_left} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded-full bg-blue-50 px-2.5 py-0.5 text-xs font-medium capitalize text-blue-700">
              {opp.type}
            </span>
            {opp.urgency === "urgent" && (
              <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-xs font-semibold text-amber-800">
                Urgent
              </span>
            )}
            {opp.status === "accepted" && (
              <span className="rounded-full bg-emerald-100 px-2.5 py-0.5 text-xs font-semibold text-emerald-800">
                Accepted
              </span>
            )}
            {opp.score !== null && (
              <span className="text-xs font-medium text-slate-500">
                Score {Math.round(opp.score)}/100
              </span>
            )}
          </div>
          <h3 className="mt-1.5 text-base font-semibold text-slate-900">
            <a
              href={opp.url.startsWith("http") ? opp.url : undefined}
              target="_blank"
              rel="noreferrer"
              className="hover:text-blue-700 hover:underline"
            >
              {opp.title}
            </a>
          </h3>
          <p className="mt-1 text-xs text-slate-500">
            Deadline: {opp.deadline ?? "Not specified"}
            {opp.missing_docs.length > 0 && (
              <span className="ml-2 text-amber-700">
                · Missing: {opp.missing_docs.join(", ")}
              </span>
            )}
          </p>

          {editingDeadlineId === opp.id && (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <input
                type="date"
                value={deadlineDraft}
                onChange={(e) => setDeadlineDraft(e.target.value)}
                className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
              />
              <button
                type="button"
                onClick={() => handleSaveDeadline(opp.id)}
                className="rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700"
              >
                Save date
              </button>
              <button
                type="button"
                onClick={() => setEditingDeadlineId(null)}
                className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs text-slate-600"
              >
                Cancel
              </button>
            </div>
          )}
        </div>
      </div>

      <div className="flex shrink-0 flex-wrap gap-2 sm:justify-end">
        <button
          type="button"
          onClick={() => {
            setEditingDeadlineId(opp.id);
            setDeadlineDraft(opp.deadline ?? "");
          }}
          className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Fix deadline
        </button>
        {opp.status !== "accepted" && (
          <button
            type="button"
            onClick={() => handleStatusChange(opp, "accepted")}
            className="rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700"
          >
            Accept
          </button>
        )}
        {opp.status !== "skipped" && (
          <button
            type="button"
            onClick={() => handleStatusChange(opp, "skipped")}
            className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50"
          >
            Skip
          </button>
        )}
      </div>
    </article>
  );

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="sticky top-0 z-10 border-b border-blue-100 bg-white">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div>
            <p className="text-lg font-bold tracking-tight text-blue-700">OppTracker</p>
            <p className="text-xs text-slate-500">
              Last run: {formatLastRun(lastRunAt)}
              {searchStatus && (
                <span className="ml-2">
                  · Searches today: {searchStatus.daily_searches_used}/
                  {searchStatus.daily_searches_limit}
                </span>
              )}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleSearchNow}
              disabled={
                startingSearch ||
                searchStatus?.status === "running" ||
                (searchStatus?.cooldown_seconds ?? 0) > 0
              }
              className="rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {searchStatus?.status === "running"
                ? "Searching…"
                : (searchStatus?.cooldown_seconds ?? 0) > 0
                  ? `Cooldown (${Math.ceil((searchStatus?.cooldown_seconds ?? 0) / 60)}m)`
                  : startingSearch
                    ? "Starting…"
                    : "Search now"}
            </button>
            <button
              type="button"
              onClick={handleLogout}
              className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              Sign out
            </button>
          </div>
        </div>
        <nav className="mx-auto flex max-w-5xl gap-1 overflow-x-auto px-4 pb-2 sm:px-6">
          {(
            [
              ["shortlist", "Shortlist"],
              ["approvals", `Approvals${pendingApprovals ? ` (${pendingApprovals})` : ""}`],
              ["add", "Add listing"],
              ["profile", "Profile"],
            ] as [Tab, string][]
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setTab(id)}
              className={`whitespace-nowrap rounded-lg px-3 py-1.5 text-sm font-medium transition ${
                tab === id
                  ? "bg-blue-600 text-white"
                  : "text-slate-600 hover:bg-blue-50 hover:text-blue-700"
              }`}
            >
              {label}
            </button>
          ))}
        </nav>
      </header>

      <main className="mx-auto max-w-5xl px-4 py-6 sm:px-6">
        {banner && (
          <div
            role="status"
            className={`mb-4 rounded-xl px-4 py-2.5 text-sm font-medium ${
              banner.kind === "ok"
                ? "border border-emerald-200 bg-emerald-50 text-emerald-800"
                : "border border-red-200 bg-red-50 text-red-700"
            }`}
          >
            {banner.text}
          </div>
        )}

        {tab === "shortlist" && (
          <div className="space-y-8">
            {grouped.needsReview.length > 0 && (
              <section className="space-y-3">
                <h2 className="text-sm font-bold uppercase tracking-wider text-amber-700">
                  Needs review ({grouped.needsReview.length})
                </h2>
                <div className="space-y-3">{grouped.needsReview.map(renderOpportunityCard)}</div>
              </section>
            )}

            <section className="space-y-3">
              <h2 className="text-sm font-bold uppercase tracking-wider text-blue-700">
                Shortlist ({grouped.active.length})
              </h2>
              {grouped.active.length === 0 ? (
                <div className="rounded-2xl border border-dashed border-blue-200 bg-white p-8 text-center text-sm text-slate-500">
                  No active opportunities yet. Use <strong>Add listing</strong> to paste a link or wait for the daily run.
                </div>
              ) : (
                <div className="space-y-3">{grouped.active.map(renderOpportunityCard)}</div>
              )}
            </section>

            {(grouped.skipped.length > 0 || grouped.closed.length > 0) && (
              <section className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-sm font-bold uppercase tracking-wider text-slate-500">
                    Skipped ({grouped.skipped.length})
                    {showClosed ? ` · Closed (${grouped.closed.length})` : ""}
                  </h2>
                  {grouped.closed.length > 0 && (
                    <button
                      type="button"
                      onClick={() => setShowClosed((prev) => !prev)}
                      className="rounded-lg border border-slate-200 bg-white px-3 py-1 text-xs font-medium text-slate-600 hover:bg-slate-50"
                    >
                      {showClosed ? "Hide closed" : `Show closed (${grouped.closed.length})`}
                    </button>
                  )}
                </div>
                {(grouped.skipped.length > 0 || showClosed) && (
                  <div className="space-y-3 opacity-80">
                    {grouped.skipped.map(renderOpportunityCard)}
                    {showClosed && grouped.closed.map(renderOpportunityCard)}
                  </div>
                )}
              </section>
            )}
          </div>
        )}

        {tab === "approvals" && (
          <section className="space-y-4">
            <h2 className="text-sm font-bold uppercase tracking-wider text-blue-700">
              Calendar Approvals
            </h2>
            {actions.length === 0 ? (
              <div className="rounded-2xl border border-dashed border-blue-200 bg-white p-8 text-center text-sm text-slate-500">
                No calendar proposals waiting yet. Accept an opportunity with a deadline to propose 4 reminder events.
              </div>
            ) : (
              actions.map((action) => (
                <article
                  key={action.id}
                  className="space-y-3 rounded-2xl border border-blue-100 bg-white p-5 shadow-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-base font-semibold text-slate-900">
                      {action.opportunity_title || "Opportunity"}
                    </h3>
                    <span className="rounded-full bg-blue-50 px-2.5 py-0.5 text-xs font-semibold capitalize text-blue-700">
                      {action.state}
                    </span>
                  </div>
                  <ul className="grid gap-2 sm:grid-cols-2">
                    {action.proposed_events.map((ev, idx) => (
                      <li
                        key={`${action.id}-${idx}`}
                        className="rounded-lg border border-slate-100 bg-slate-50 px-3 py-2 text-xs text-slate-700"
                      >
                        <p className="font-semibold text-slate-900">{ev.summary}</p>
                        <p className="text-slate-500">{ev.date} (all-day)</p>
                      </li>
                    ))}
                  </ul>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-slate-600">
                      Preparation note
                    </label>
                    <textarea
                      rows={2}
                      value={noteDrafts[action.id] ?? action.note}
                      onChange={(e) =>
                        setNoteDrafts((prev) => ({ ...prev, [action.id]: e.target.value }))
                      }
                      disabled={action.state !== "pending"}
                      className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-800 disabled:bg-slate-50"
                    />
                  </div>
                  {action.state === "pending" && (
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={() => handleDecision(action, "approve")}
                        className="rounded-lg bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-700"
                      >
                        Approve & add 4 events
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDecision(action, "edit")}
                        className="rounded-lg border border-blue-200 px-4 py-2 text-xs font-semibold text-blue-700 hover:bg-blue-50"
                      >
                        Save note & approve
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDecision(action, "reject")}
                        className="rounded-lg border border-slate-200 px-4 py-2 text-xs font-medium text-slate-600 hover:bg-slate-50"
                      >
                        Reject
                      </button>
                    </div>
                  )}
                  {action.calendar_event_ids.length > 0 && (
                    <p className="text-xs text-emerald-700">
                      Synced {action.calendar_event_ids.length} calendar event(s).
                    </p>
                  )}
                </article>
              ))
            )}
          </section>
        )}

        {tab === "add" && (
          <section className="mx-auto max-w-2xl rounded-2xl border border-blue-100 bg-white p-6 shadow-xs">
            <h2 className="text-lg font-semibold text-slate-900">Add a listing</h2>
            <p className="mt-1 text-sm text-slate-500">
              Paste a public link or copy the listing text. OppTracker extracts details and scores it against your profile.
            </p>
            <form onSubmit={handleAddListing} className="mt-5 space-y-4">
              <div>
                <label htmlFor="listing-url" className="mb-1 block text-sm font-medium text-slate-700">
                  Listing URL
                </label>
                <input
                  id="listing-url"
                  type="url"
                  value={listingUrl}
                  onChange={(e) => setListingUrl(e.target.value)}
                  placeholder="https://example.org/fellowship"
                  className="w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm outline-none focus:border-blue-600 focus:ring-2 focus:ring-blue-100"
                />
              </div>
              <div>
                <label htmlFor="listing-text" className="mb-1 block text-sm font-medium text-slate-700">
                  Or paste listing text
                </label>
                <textarea
                  id="listing-text"
                  rows={6}
                  value={listingText}
                  onChange={(e) => setListingText(e.target.value)}
                  placeholder="Paste eligibility, deadline, and required documents…"
                  className="w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm outline-none focus:border-blue-600 focus:ring-2 focus:ring-blue-100"
                />
              </div>
              <button
                type="submit"
                disabled={adding}
                className="rounded-lg bg-blue-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-60"
              >
                {adding ? "Extracting…" : "Extract & score listing"}
              </button>
            </form>
          </section>
        )}

        {tab === "profile" && (
          <section className="mx-auto max-w-2xl rounded-2xl border border-blue-100 bg-white p-6 shadow-xs">
            <h2 className="text-lg font-semibold text-slate-900">Student Profile</h2>
            <p className="mt-1 text-sm text-slate-500">
              Used for eligibility checks, scoring, and document readiness. Never send name or contact details here.
            </p>
            <form onSubmit={handleSaveProfile} className="mt-5 grid gap-4 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <label className="mb-1 block text-sm font-medium text-slate-700">Degree</label>
                <input
                  value={degree}
                  onChange={(e) => setDegree(e.target.value)}
                  placeholder="BS Computer Science"
                  className="w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm"
                />
              </div>
              <div>
                <label className="mb-1 block text-sm font-medium text-slate-700">Semester</label>
                <input
                  type="number"
                  min={1}
                  max={16}
                  value={semester}
                  onChange={(e) => setSemester(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm"
                />
              </div>
              <div>
                <label className="mb-1 block text-sm font-medium text-slate-700">CGPA</label>
                <input
                  type="number"
                  step="0.01"
                  min={0}
                  max={4}
                  value={cgpa}
                  onChange={(e) => setCgpa(e.target.value)}
                  placeholder="3.60"
                  className="w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm"
                />
              </div>
              <div className="sm:col-span-2">
                <label className="mb-1 block text-sm font-medium text-slate-700">Nationality</label>
                <input
                  value={nationality}
                  onChange={(e) => setNationality(e.target.value)}
                  placeholder="Pakistan"
                  className="w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm"
                />
              </div>
              <div className="sm:col-span-2">
                <label className="mb-1 block text-sm font-medium text-slate-700">
                  Skills (comma-separated)
                </label>
                <input
                  value={skillsText}
                  onChange={(e) => setSkillsText(e.target.value)}
                  placeholder="Python, React, FastAPI, Machine Learning"
                  className="w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm"
                />
              </div>
              <div className="sm:col-span-2">
                <label className="mb-1 block text-sm font-medium text-slate-700">
                  Interests (comma-separated)
                </label>
                <input
                  value={interestsText}
                  onChange={(e) => setInterestsText(e.target.value)}
                  placeholder="AI Systems, Research, Distributed Systems"
                  className="w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm"
                />
              </div>
              <div className="sm:col-span-2">
                <label className="mb-1 block text-sm font-medium text-slate-700">
                  Target countries (comma-separated)
                </label>
                <input
                  value={countriesText}
                  onChange={(e) => setCountriesText(e.target.value)}
                  placeholder="Germany, UK, Switzerland, Remote"
                  className="w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm"
                />
              </div>
              <div className="sm:col-span-2">
                <label className="mb-1 block text-sm font-medium text-slate-700">
                  Documents ready (legacy checklist, comma-separated)
                </label>
                <input
                  value={docsText}
                  onChange={(e) => setDocsText(e.target.value)}
                  placeholder="CV, Transcript, Passport"
                  className="w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm"
                />
              </div>
              <div className="sm:col-span-2 rounded-xl border border-blue-100 bg-blue-50/50 p-4 space-y-3">
                <label className="flex items-center gap-2 text-sm font-medium text-slate-800">
                  <input
                    type="checkbox"
                    checked={emailRemindersEnabled}
                    onChange={(e) => setEmailRemindersEnabled(e.target.checked)}
                    className="h-4 w-4 rounded border-slate-300 text-blue-600"
                  />
                  Email me deadline reminders (7, 3, and 1 days before for accepted & approved items)
                </label>
                <input
                  type="email"
                  value={reminderEmail}
                  onChange={(e) => setReminderEmail(e.target.value)}
                  placeholder="Your email (must match ALERT_EMAIL)"
                  className="w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm"
                />
              </div>
              <div className="sm:col-span-2 flex items-center gap-3">
                <button
                  type="submit"
                  disabled={savingProfile}
                  className="rounded-lg bg-blue-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-60"
                >
                  {savingProfile ? "Saving…" : "Save profile"}
                </button>
                {profile?.updated_at && (
                  <span className="text-xs text-slate-500">
                    Updated {formatLastRun(profile.updated_at)}
                  </span>
                )}
              </div>
            </form>

            <div className="mt-8 border-t border-slate-100 pt-6">
              <h3 className="text-base font-semibold text-slate-900">Uploaded Documents (PDF only, max 2 MB)</h3>
              <p className="mt-1 text-xs text-slate-500">
                Stored in Neon Postgres. Document contents are never sent to Groq.
              </p>
              <form onSubmit={handleUploadDocument} className="mt-4 grid gap-3 sm:grid-cols-4">
                <select
                  value={docType}
                  onChange={(e) => setDocType(e.target.value)}
                  className="rounded-lg border border-slate-300 px-3 py-2 text-sm"
                >
                  <option value="cv">CV</option>
                  <option value="transcript">Transcript</option>
                  <option value="sop">SOP</option>
                  <option value="reference letter">Reference Letter</option>
                  <option value="passport">Passport</option>
                  <option value="ielts">IELTS</option>
                  <option value="other">Other</option>
                </select>
                <input
                  type="date"
                  value={docIssuedDate}
                  onChange={(e) => setDocIssuedDate(e.target.value)}
                  className="rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  aria-label="Issue date"
                />
                <input
                  type="file"
                  accept="application/pdf,.pdf"
                  onChange={(e) => setDocFile(e.target.files?.[0] ?? null)}
                  className="text-xs text-slate-600 file:mr-2 file:rounded-lg file:border-0 file:bg-blue-50 file:px-3 file:py-2 file:text-xs file:font-semibold file:text-blue-700"
                />
                <button
                  type="submit"
                  disabled={uploadingDoc}
                  className="rounded-lg bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-700 disabled:opacity-60"
                >
                  {uploadingDoc ? "Uploading…" : "Upload PDF"}
                </button>
              </form>

              <ul className="mt-4 space-y-2">
                {documents.length === 0 ? (
                  <li className="text-xs text-slate-500">No documents uploaded yet.</li>
                ) : (
                  documents.map((doc) => (
                    <li
                      key={doc.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 px-3 py-2 text-xs"
                    >
                      <div>
                        <span className="font-semibold capitalize text-slate-900">{doc.doc_type}</span>
                        <span className="ml-2 text-slate-500">{doc.filename}</span>
                        <span className="ml-2 text-slate-400">
                          ({Math.round(doc.size_bytes / 1024)} KB)
                        </span>
                        {doc.issued_date && (
                          <span className="ml-2 text-slate-500">Issued {doc.issued_date}</span>
                        )}
                        {!doc.is_readable && (
                          <span className="ml-2 rounded bg-red-50 px-1.5 py-0.5 font-medium text-red-700">
                            {doc.read_error || "Unreadable"}
                          </span>
                        )}
                      </div>
                      <div className="flex gap-2">
                        <a
                          href={`/api/documents/${doc.id}/download`}
                          className="font-medium text-blue-700 hover:underline"
                        >
                          Download
                        </a>
                        <button
                          type="button"
                          onClick={() => handleDeleteDocument(doc.id)}
                          className="font-medium text-red-600 hover:underline"
                        >
                          Delete
                        </button>
                      </div>
                    </li>
                  ))
                )}
              </ul>
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
