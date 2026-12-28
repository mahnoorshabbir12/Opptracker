import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import {
  ActionItem,
  ApplicationStage,
  AdminAccount,
  AuthUser,
  DocumentItem,
  Opportunity,
  Profile,
  SearchRunStatus,
  api,
} from "./api";
import LandingPage from "./LandingPage";

type AuthState = "loading" | "unauthenticated" | "authenticated";
type AuthView = "landing" | "login";
type Tab = "shortlist" | "approvals" | "add" | "profile" | "accounts";
type ShortlistFilter = "all" | "due-soon" | "missing-docs" | "accepted" | "favorites";
type ShortlistSort = "recommended" | "deadline" | "score" | "recent";

const APPLICATION_STAGES: { value: ApplicationStage; label: string }[] = [
  { value: "not_started", label: "Not started" },
  { value: "preparing", label: "Preparing" },
  { value: "submitted", label: "Submitted" },
  { value: "interview", label: "Interview" },
  { value: "decision_received", label: "Decision received" },
];

const SEARCH_TIPS = [
  "Save strong matches with ☆ Save and find them under Saved.",
  "Accepted opportunities can track your progress from preparation to decision.",
  "Use Fix deadline if an official listing changes its application date.",
];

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

function BrandMark({ size = "md" }: { size?: "sm" | "md" }) {
  const box = size === "sm" ? "h-8 w-8 rounded-lg" : "h-10 w-10 rounded-xl";
  const icon = size === "sm" ? "h-4 w-4" : "h-5 w-5";
  return (
    <span
      className={`inline-flex shrink-0 items-center justify-center bg-gradient-to-br from-orange-500 to-orange-600 text-white shadow-sm shadow-orange-200 ${box}`}
      aria-hidden="true"
    >
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" className={icon}>
        <circle cx="12" cy="12" r="8" />
        <polygon points="10 10 16 8 14 14 8 16 10 10" fill="currentColor" fillOpacity="0.25" />
      </svg>
    </span>
  );
}

function DaysBadge({ daysLeft }: { daysLeft: number | null }) {
  if (daysLeft === null) {
    return (
      <div className="flex h-16 w-16 shrink-0 flex-col items-center justify-center rounded-xl border border-amber-200/80 bg-amber-50 text-amber-800">
        <span className="text-xl font-bold leading-none">?</span>
        <span className="mt-1 text-[10px] font-semibold uppercase tracking-wide">TBD</span>
      </div>
    );
  }
  const urgent = daysLeft <= 7 && daysLeft >= 0;
  const closed = daysLeft < 0;
  const tone = closed
    ? "border border-stone-200 bg-stone-100 text-stone-400"
    : urgent
      ? "bg-gradient-to-br from-orange-500 to-orange-600 text-white shadow-sm shadow-orange-200"
      : "border border-orange-200/80 bg-orange-50 text-orange-700";

  return (
    <div className={`flex h-16 w-16 shrink-0 flex-col items-center justify-center rounded-xl ${tone}`}>
      <span className="text-2xl font-bold leading-none">{closed ? "—" : daysLeft}</span>
      <span className="mt-1 text-[10px] font-semibold uppercase tracking-wide">
        {closed ? "closed" : daysLeft === 1 ? "day" : "days"}
      </span>
    </div>
  );
}

function formatDuration(seconds: number): string {
  const safe = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(safe / 3600);
  const minutes = Math.floor((safe % 3600) / 60);
  const remainder = safe % 60;
  return hours > 0
    ? `${hours}h ${String(minutes).padStart(2, "0")}m`
    : `${minutes}m ${String(remainder).padStart(2, "0")}s`;
}

function PreparationTimer({
  opportunity,
  onStart,
  onStop,
}: {
  opportunity: Opportunity;
  onStart: (opportunity: Opportunity) => void;
  onStop: (opportunity: Opportunity) => void;
}) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!opportunity.preparation_started_at) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [opportunity.preparation_started_at]);
  const startedAt = opportunity.preparation_started_at
    ? new Date(opportunity.preparation_started_at).getTime()
    : null;
  const elapsed = opportunity.preparation_seconds + (startedAt ? Math.max(0, Math.floor((now - startedAt) / 1000)) : 0);
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2 rounded-xl border border-orange-100 bg-orange-50/50 px-3 py-2">
      <span className="text-xs font-semibold tabular-nums text-stone-700">Prep time · {formatDuration(elapsed)}</span>
      {startedAt ? (
        <button type="button" onClick={() => onStop(opportunity)} className="rounded-lg bg-stone-800 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-stone-700">Pause timer</button>
      ) : (
        <button type="button" onClick={() => onStart(opportunity)} className="rounded-lg border border-orange-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-orange-800 hover:bg-orange-50">Start timer</button>
      )}
      <span className="text-[10px] text-stone-500">Saved to your preparation history</span>
    </div>
  );
}

const inputClass =
  "w-full rounded-xl border border-stone-300 bg-white px-3.5 py-2.5 text-sm text-stone-900 placeholder:text-stone-400 outline-none transition focus:border-orange-500 focus:ring-2 focus:ring-orange-100";

export default function App() {
  const [authState, setAuthState] = useState<AuthState>("loading");
  const [authView, setAuthView] = useState<AuthView>("landing");
  const [currentUser, setCurrentUser] = useState<AuthUser | null>(null);
  const [loginEmail, setLoginEmail] = useState("");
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
  const [emailRemindersEnabled, setEmailRemindersEnabled] = useState(false);
  const [reminderEmail, setReminderEmail] = useState("");
  const [ownerCalendarId, setOwnerCalendarId] = useState("");
  const [savingProfile, setSavingProfile] = useState(false);

  // v2: Search now state
  const [searchStatus, setSearchStatus] = useState<SearchRunStatus | null>(null);
  const [startingSearch, setStartingSearch] = useState(false);
  const [searchTipIndex, setSearchTipIndex] = useState(0);

  // Loading & error states (never disguise fetch failures as empty lists)
  const [dataLoading, setDataLoading] = useState(false);
  const [dataError, setDataError] = useState<string | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [docsError, setDocsError] = useState<string | null>(null);
  const [actionsError, setActionsError] = useState<string | null>(null);
  const [lastKnownAdded, setLastKnownAdded] = useState(0);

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
  const [shortlistQuery, setShortlistQuery] = useState("");
  const [shortlistFilter, setShortlistFilter] = useState<ShortlistFilter>("all");
  const [shortlistSort, setShortlistSort] = useState<ShortlistSort>("recommended");
  const [opportunityNotes, setOpportunityNotes] = useState<Record<string, string>>({});

  // Owner-only account management
  const [adminAccounts, setAdminAccounts] = useState<AdminAccount[]>([]);
  const [adminError, setAdminError] = useState<string | null>(null);
  const [newAccountEmail, setNewAccountEmail] = useState("");
  const [newAccountName, setNewAccountName] = useState("");
  const [newAccountPassword, setNewAccountPassword] = useState("");
  const [newAccountCalendar, setNewAccountCalendar] = useState("");
  const [creatingAccount, setCreatingAccount] = useState(false);
  const [calendarDrafts, setCalendarDrafts] = useState<Record<string, string>>({});

  const flash = (kind: "ok" | "err", text: string) => {
    setBanner({ kind, text });
    window.setTimeout(() => setBanner(null), 4000);
  };

  const refreshOpportunities = useCallback(async () => {
    try {
      const oppData = await api.listOpportunities();
      setOpportunities(oppData.items);
      setLastRunAt(oppData.last_run_at);
      setDataError(null);
    } catch (err) {
      setDataError(err instanceof Error ? err.message : "Failed to load opportunities");
    }
  }, []);

  const loadAllData = useCallback(async () => {
    setDataLoading(true);
    setDataError(null);
    setStatusError(null);
    setDocsError(null);
    setActionsError(null);

    const [oppRes, profRes, statusRes, docsRes, actionsRes] = await Promise.allSettled([
      api.listOpportunities(),
      api.getProfile(),
      api.searchNowStatus(),
      api.listDocuments(),
      api.listActions(),
    ]);

    if (oppRes.status === "fulfilled") {
      setOpportunities(oppRes.value.items);
      setOpportunityNotes((previous) => {
        const next = { ...previous };
        for (const item of oppRes.value.items) {
          if (!(item.id in next)) next[item.id] = item.notes ?? "";
        }
        return next;
      });
      setLastRunAt(oppRes.value.last_run_at);
    } else {
      setDataError(
        oppRes.reason instanceof Error
          ? oppRes.reason.message
          : "Failed to load shortlist from server."
      );
    }

    if (profRes.status === "fulfilled") {
      const profData = profRes.value;
      setProfile(profData);
      setDegree(profData.degree);
      setSemester(String(profData.semester));
      setCgpa(profData.cgpa === null ? "" : String(profData.cgpa));
      setNationality(profData.nationality);
      setSkillsText(profData.skills.join(", "));
      setInterestsText(profData.interests.join(", "));
      setCountriesText(profData.target_countries.join(", "));
      setEmailRemindersEnabled(Boolean(profData.email_reminders_enabled));
      setReminderEmail(profData.reminder_email ?? "");
      setOwnerCalendarId(profData.calendar_id ?? "");
      if (profData.is_owner) {
        api.listAccounts()
          .then((result) => {
            setAdminAccounts(result.items);
            setAdminError(null);
          })
          .catch((err) => setAdminError(err instanceof Error ? err.message : "Could not load accounts."));
      } else {
        setAdminAccounts([]);
      }
    } else {
      flash(
        "err",
        profRes.reason instanceof Error ? profRes.reason.message : "Failed to load profile."
      );
    }

    if (statusRes.status === "fulfilled") {
      setSearchStatus(statusRes.value);
      setLastKnownAdded(statusRes.value.run?.added ?? 0);
    } else {
      setStatusError(
        statusRes.reason instanceof Error
          ? statusRes.reason.message
          : "Could not load search status."
      );
    }

    if (docsRes.status === "fulfilled") {
      setDocuments(docsRes.value.items);
    } else {
      setDocsError(
        docsRes.reason instanceof Error ? docsRes.reason.message : "Could not load documents."
      );
    }

    if (actionsRes.status === "fulfilled") {
      setActions(actionsRes.value.items);
      setNoteDrafts((prev) => {
        const next = { ...prev };
        for (const item of actionsRes.value.items) {
          if (!(item.id in next)) next[item.id] = item.note;
        }
        return next;
      });
    } else {
      setActionsError(
        actionsRes.reason instanceof Error
          ? actionsRes.reason.message
          : "Could not load approvals."
      );
    }

    setDataLoading(false);
  }, []);

  // Poll active runs frequently and re-check cooldowns so the button unlocks without reload.
  useEffect(() => {
    const isRunning = searchStatus?.status === "running";
    const onCooldown = (searchStatus?.cooldown_seconds ?? 0) > 0;
    if (authState !== "authenticated" || (!isRunning && !onCooldown)) {
      return;
    }

    let cancelled = false;
    const interval = window.setInterval(async () => {
      try {
        const st = await api.searchNowStatus();
        if (cancelled) return;
        setSearchStatus(st);
        setStatusError(null);
        const addedNow = st.run?.added ?? 0;
        if (isRunning && (addedNow !== lastKnownAdded || st.status !== "running")) {
          setLastKnownAdded(addedNow);
          await refreshOpportunities();
        }
        if (st.status === "completed") {
          flash(
            "ok",
            `Search complete: ${st.run?.added ?? 0} added from ${st.run?.found ?? 0} found.`
          );
        } else if (st.status === "interrupted") {
          flash("err", "Search was interrupted before finishing. Next run will resume.");
        }
      } catch (err) {
        if (!cancelled) {
          setStatusError(
            err instanceof Error ? err.message : "Lost connection while polling search status."
          );
        }
      }
    }, isRunning ? 3000 : 10000);

    return () => {
      cancelled = true;
      window.clearInterval(interval);
    };
  }, [authState, searchStatus?.status, searchStatus?.cooldown_seconds, lastKnownAdded, refreshOpportunities]);

  useEffect(() => {
    if (searchStatus?.status !== "running") {
      setSearchTipIndex(0);
      return;
    }
    const interval = window.setInterval(() => {
      setSearchTipIndex((index) => (index + 1) % SEARCH_TIPS.length);
    }, 4500);
    return () => window.clearInterval(interval);
  }, [searchStatus?.status]);

  useEffect(() => {
    api
      .authStatus()
      .then((res) => {
        setCurrentUser(res.user ?? null);
        setAuthState(res.authenticated ? "authenticated" : "unauthenticated");
      })
      .catch(() => setAuthState("unauthenticated"));
  }, []);

  useEffect(() => {
    if (authState === "authenticated") {
      loadAllData();
    }
  }, [authState, loadAllData]);

  const visibleGroups = useMemo(() => {
    const term = shortlistQuery.trim().toLowerCase();
    const visible = opportunities.filter((opportunity) => {
      const matchesSearch = !term || [opportunity.title, opportunity.type, opportunity.url]
        .some((value) => value.toLowerCase().includes(term));
      const matchesFilter =
        shortlistFilter === "all" ||
        (shortlistFilter === "due-soon" && opportunity.days_left !== null && opportunity.days_left >= 0 && opportunity.days_left <= 7) ||
        (shortlistFilter === "missing-docs" && (opportunity.missing_docs.length + opportunity.unreadable_docs.length + opportunity.expired_docs.length > 0)) ||
        (shortlistFilter === "accepted" && opportunity.status === "accepted") ||
        (shortlistFilter === "favorites" && opportunity.is_favorite);
      return matchesSearch && matchesFilter;
    });

    visible.sort((a, b) => {
      if (shortlistSort === "deadline") return (a.days_left ?? Number.POSITIVE_INFINITY) - (b.days_left ?? Number.POSITIVE_INFINITY);
      if (shortlistSort === "score") return (b.score ?? -1) - (a.score ?? -1);
      if (shortlistSort === "recent") return new Date(b.updated_at ?? 0).getTime() - new Date(a.updated_at ?? 0).getTime();
      return (b.score ?? -1) - (a.score ?? -1) || (a.days_left ?? Number.POSITIVE_INFINITY) - (b.days_left ?? Number.POSITIVE_INFINITY);
    });

    return {
      needsReview: visible.filter((opportunity) => opportunity.status === "needs_review"),
      active: visible.filter((opportunity) => opportunity.status === "new" || opportunity.status === "accepted"),
      skipped: visible.filter((opportunity) => opportunity.status === "skipped"),
      closed: visible.filter((opportunity) => opportunity.status === "closed"),
    };
  }, [opportunities, shortlistQuery, shortlistFilter, shortlistSort]);

  const shortlistStats = useMemo(() => {
    const tracked = opportunities.filter((opportunity) => opportunity.status !== "closed" && opportunity.status !== "skipped");
    return {
      tracked: tracked.length,
      dueSoon: tracked.filter((opportunity) => opportunity.days_left !== null && opportunity.days_left >= 0 && opportunity.days_left <= 7).length,
      missingDocs: tracked.filter((opportunity) => opportunity.missing_docs.length + opportunity.unreadable_docs.length + opportunity.expired_docs.length > 0).length,
      accepted: opportunities.filter((opportunity) => opportunity.status === "accepted").length,
      favorites: opportunities.filter((opportunity) => opportunity.is_favorite).length,
    };
  }, [opportunities]);

  const pendingApprovals = actions.filter((a) => a.state === "pending").length;
  const availableTabs: [Tab, string][] = [
    ["shortlist", "Shortlist"],
    ["approvals", `Approvals${pendingApprovals ? ` (${pendingApprovals})` : ""}`],
    ["add", "Add listing"],
    ["profile", "Profile"],
  ];
  if (currentUser?.role === "owner") availableTabs.push(["accounts", "Accounts"]);

  async function handleLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoginError(null);
    setSubmitting(true);
    try {
      const res = await api.login(loginEmail.trim(), password);
      setCurrentUser(res.user ?? null);
      setPassword("");
      setAuthState("authenticated");
    } catch (err) {
      setLoginError(err instanceof Error ? err.message : "Invalid email or password");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleLogout() {
    await api.logout();
    setCurrentUser(null);
    setOpportunities([]);
    setOpportunityNotes({});
    setActions([]);
    setDocuments([]);
    setProfile(null);
    setAuthView("landing");
    setAuthState("unauthenticated");
  }

  async function handleStatusChange(opp: Opportunity, status: Opportunity["status"]) {
    try {
      const updated = await api.patchOpportunity(opp.id, { status });
      setOpportunities((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      flash("ok", `Marked "${opp.title}" as ${status}.`);
      api
        .listActions()
        .then((res) => setActions(res.items))
        .catch(() => {});
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Update failed");
    }
  }

  async function handleFavoriteToggle(opp: Opportunity) {
    try {
      const updated = await api.patchOpportunity(opp.id, { is_favorite: !opp.is_favorite });
      setOpportunities((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      flash("ok", updated.is_favorite ? "Added to saved opportunities." : "Removed from saved opportunities.");
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Could not update saved opportunities");
    }
  }

  async function handleApplicationStageChange(opp: Opportunity, application_stage: ApplicationStage) {
    try {
      const updated = await api.patchOpportunity(opp.id, { application_stage });
      setOpportunities((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      const label = APPLICATION_STAGES.find((stage) => stage.value === application_stage)?.label;
      flash("ok", `Application stage: ${label}.`);
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Could not update application stage");
    }
  }

  async function handleSaveOpportunityNotes(opp: Opportunity) {
    const notes = opportunityNotes[opp.id] ?? opp.notes ?? "";
    if (notes.length > 2000) {
      flash("err", "Notes must be 2,000 characters or fewer.");
      return;
    }
    try {
      const updated = await api.patchOpportunity(opp.id, { notes });
      setOpportunities((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      setOpportunityNotes((prev) => ({ ...prev, [opp.id]: updated.notes }));
      flash("ok", "Personal notes saved.");
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Could not save notes");
    }
  }

  async function handlePreparationTimer(opp: Opportunity, action: "start" | "stop") {
    try {
      const updated = action === "start"
        ? await api.startPreparation(opp.id)
        : await api.stopPreparation(opp.id);
      setOpportunities((prev) => prev.map((item) => item.id === updated.id ? updated : item));
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Could not update preparation timer");
    }
  }

  function openEmailDraft(opp: Opportunity) {
    const subject = `Application question: ${opp.title}`;
    const body = [
      "Hello,",
      "",
      `I am preparing an application for ${opp.title}.`,
      opp.deadline ? `The listed deadline is ${opp.deadline}.` : "",
      `Opportunity details: ${opp.url}`,
      "",
      "Could you please clarify the application requirements and any questions I have listed below?",
      "",
      "Thank you,",
    ].filter(Boolean).join("\n");
    const composeUrl = `https://mail.google.com/mail/?view=cm&fs=1&su=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
    window.open(composeUrl, "_blank", "noopener,noreferrer");
  }

  function handleExportCsv() {
    const csvCell = (value: string | number | boolean | null | undefined) => {
      let cell = String(value ?? "");
      if (/^[\u0000-\u0020]*[=+\-@]/.test(cell)) cell = `'${cell}`;
      return `"${cell.replace(/"/g, '""')}"`;
    };
    const rows: (string | number | boolean | null | undefined)[][] = [
      ["Title", "Type", "Deadline", "Days left", "Score", "Status", "Application stage", "Saved", "Link", "Personal notes"],
      ...opportunities.map((opp) => [
        opp.title,
        opp.type,
        opp.deadline,
        opp.days_left,
        opp.score,
        opp.status,
        APPLICATION_STAGES.find((stage) => stage.value === opp.application_stage)?.label ?? opp.application_stage,
        opp.is_favorite,
        opp.url,
        opp.notes,
      ]),
    ];
    const csv = `\uFEFF${rows.map((row) => row.map(csvCell).join(",")).join("\r\n")}`;
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `opptracker-shortlist-${new Date().toISOString().slice(0, 10)}.csv`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    flash("ok", `Exported ${opportunities.length} opportunities to CSV.`);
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
      setOpportunityNotes((prev) => ({ ...prev, [created.id]: created.notes ?? "" }));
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
        documents_ready: [],
        calendar_id: profile?.is_owner ? ownerCalendarId.trim() || null : profile?.calendar_id ?? null,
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

  async function handleCreateAccount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setCreatingAccount(true);
    setAdminError(null);
    try {
      const created = await api.createAccount({
        email: newAccountEmail.trim(),
        name: newAccountName.trim(),
        password: newAccountPassword,
        calendar_id: newAccountCalendar.trim() || null,
      });
      setAdminAccounts((accounts) => [...accounts, created]);
      setNewAccountEmail("");
      setNewAccountName("");
      setNewAccountPassword("");
      setNewAccountCalendar("");
      flash("ok", `Account created for ${created.email}.`);
    } catch (err) {
      setAdminError(err instanceof Error ? err.message : "Could not create account.");
    } finally {
      setCreatingAccount(false);
    }
  }

  async function handleAssignCalendar(userId: string) {
    const calendarId = (calendarDrafts[userId] ?? "").trim() || null;
    setAdminError(null);
    try {
      await api.assignCalendar(userId, calendarId);
      setAdminAccounts((accounts) => accounts.map((account) =>
        account.id === userId ? { ...account, calendar_id: calendarId } : account
      ));
      flash("ok", "Calendar assignment saved.");
    } catch (err) {
      setAdminError(err instanceof Error ? err.message : "Could not assign calendar.");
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
      await refreshOpportunities();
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
      await refreshOpportunities();
      flash("ok", "Document deleted.");
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Delete failed");
    }
  }

  async function handleReplaceDocument(id: string, file: File) {
    setUploadingDoc(true);
    try {
      const replaced = await api.replaceDocument(id, file);
      setDocuments((prev) => prev.map((doc) => (doc.id === id ? replaced : doc)));
      await refreshOpportunities();
      flash(replaced.is_readable ? "ok" : "err", replaced.is_readable
        ? `Replaced ${replaced.filename}.`
        : `Replaced with warning: ${replaced.read_error || "unreadable PDF"}`);
    } catch (err) {
      flash("err", err instanceof Error ? err.message : "Replace failed");
    } finally {
      setUploadingDoc(false);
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
      <main className="flex min-h-screen items-center justify-center bg-[#fffaf5] px-4">
        <div className="flex items-center gap-3 text-sm font-medium text-stone-500">
          <span className="h-2.5 w-2.5 animate-pulse rounded-full bg-orange-500" />
          Checking session…
        </div>

      </main>
    );
  }

  if (authState === "unauthenticated") {
    if (authView === "landing") {
      return (
        <LandingPage
          onLogin={() => {
            setLoginError(null);
            setAuthView("login");
          }}
        />
      );
    }

    return (
      <main className="flex min-h-screen items-center justify-center bg-gradient-to-br from-orange-100/70 via-[#fffaf5] to-white px-4 py-10">
        <section className="w-full max-w-sm overflow-hidden rounded-2xl border border-orange-100 bg-white shadow-lg shadow-orange-950/[0.06]">
          <div className="h-1.5 bg-gradient-to-r from-orange-400 via-orange-500 to-orange-600" />
          <div className="p-6 sm:p-8">
            <div className="mb-5 flex items-center gap-3">
              <BrandMark />
              <div>
                <p className="text-xs font-bold uppercase tracking-widest text-orange-600">
                  OppTracker
                </p>
                <h1 className="text-2xl font-bold tracking-tight text-stone-900">Log in</h1>
              </div>
            </div>
            <p className="mb-5 text-sm leading-relaxed text-stone-500">
              Sign in with the email and password provided by your workspace owner.
            </p>
            <form onSubmit={handleLogin} className="space-y-4">
              <div>
                <label htmlFor="login-email" className="mb-1.5 block text-sm font-medium text-stone-700">
                  Email
                </label>
                <input
                  id="login-email"
                  type="email"
                  autoComplete="email"
                  required
                  value={loginEmail}
                  onChange={(e) => setLoginEmail(e.target.value)}
                  className={inputClass}
                  placeholder="you@example.com"
                />
              </div>
              <div>
                <label htmlFor="password" className="mb-1.5 block text-sm font-medium text-stone-700">
                  Password
                </label>
                <input
                  id="password"
                  type="password"
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className={inputClass}
                  placeholder="Enter password"
                />
              </div>
              {loginError && (
                <p
                  role="alert"
                  className="rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700"
                >
                  {loginError}
                </p>
              )}
              <button
                type="submit"
                disabled={submitting}
                className="w-full rounded-xl bg-gradient-to-r from-orange-500 to-orange-600 px-4 py-2.5 text-sm font-semibold text-white shadow-sm shadow-orange-200 transition hover:from-orange-600 hover:to-orange-700 disabled:opacity-60"
              >
                {submitting ? "Signing in…" : "Log in"}
              </button>
            </form>
            <div className="mt-5 flex items-center justify-between text-xs text-stone-500">
              <button
                type="button"
                onClick={() => {
                  setLoginError(null);
                  setAuthView("landing");
                }}
                className="hover:text-stone-800"
              >
                ← Back
              </button>
              <span>Accounts are provided by the workspace owner.</span>
            </div>
          </div>
        </section>
      </main>
    );
  }

  const renderOpportunityCard = (opp: Opportunity) => (
    <article
      key={opp.id}
      className="flex flex-col gap-4 rounded-2xl border border-orange-100 bg-white p-4 shadow-sm shadow-orange-950/[0.03] transition hover:border-orange-200 hover:shadow-md hover:shadow-orange-950/[0.05] sm:flex-row sm:items-start sm:justify-between"
    >
      <div className="flex min-w-0 gap-4">
        <DaysBadge daysLeft={opp.days_left} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded-full bg-orange-50 px-2.5 py-0.5 text-xs font-semibold capitalize text-orange-700 ring-1 ring-inset ring-orange-200/70">
              {opp.type}
            </span>
            {opp.urgency === "urgent" && (
              <span className="rounded-full bg-orange-100 px-2.5 py-0.5 text-xs font-semibold text-orange-800">
                Urgent
              </span>
            )}
            {opp.status === "accepted" && (
              <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-700 ring-1 ring-inset ring-emerald-200/80">
                Accepted
              </span>
            )}
            {opp.score !== null && (
              <span className="text-xs font-medium text-stone-500">
                Score {Math.round(opp.score)}/100
              </span>
            )}
          </div>
          <h3 className="mt-1.5 text-base font-semibold leading-snug text-stone-900">
            <a
              href={opp.url.startsWith("http") ? opp.url : undefined}
              target="_blank"
              rel="noreferrer"
              className="transition hover:text-orange-600 hover:underline"
            >
              {opp.title}
            </a>
          </h3>
          <p className="mt-1 text-xs text-stone-500">
            Deadline: <span className="font-medium text-stone-700">{opp.deadline ?? "Not specified"}</span>
            {opp.missing_docs.length > 0 && (
              <span className="ml-2 font-medium text-orange-700">
                · Documents to prepare: {opp.missing_docs.join(", ")}
              </span>
            )}
          </p>
          {opp.source_checked_at && (
            <p className="mt-1 text-[11px] text-emerald-700">
              Source re-checked {new Date(opp.source_checked_at).toLocaleDateString()} · verify details at the source before applying.
            </p>
          )}
          {(opp.unreadable_docs.length > 0 || opp.expired_docs.length > 0) && (
            <p className="mt-1 text-xs font-medium text-red-700">
              {[
                opp.unreadable_docs.length > 0 && `Unreadable: ${opp.unreadable_docs.join(", ")}`,
                opp.expired_docs.length > 0 && `Expired: ${opp.expired_docs.join(", ")}`,
              ].filter(Boolean).join(" · ")}
            </p>
          )}

          {opp.status === "accepted" && (
            <label className="mt-3 inline-flex flex-wrap items-center gap-2 text-xs font-medium text-stone-600">
              Application stage
              <select
                aria-label={`Application stage for ${opp.title}`}
                value={opp.application_stage}
                onChange={(event) => handleApplicationStageChange(opp, event.target.value as ApplicationStage)}
                className="rounded-lg border border-stone-200 bg-white px-2.5 py-1.5 text-xs text-stone-700 outline-none focus:border-orange-400 focus:ring-2 focus:ring-orange-100"
              >
                {APPLICATION_STAGES.map((stage) => (
                  <option key={stage.value} value={stage.value}>{stage.label}</option>
                ))}
              </select>
            </label>
          )}

          {opp.status === "accepted" && (
            <PreparationTimer
              opportunity={opp}
              onStart={(item) => void handlePreparationTimer(item, "start")}
              onStop={(item) => void handlePreparationTimer(item, "stop")}
            />
          )}

          <details className="mt-3 rounded-xl border border-stone-200 bg-stone-50/60 px-3 py-2">
            <summary className="cursor-pointer text-xs font-semibold text-stone-700">
              Personal notes{opp.notes ? " · saved" : ""}
            </summary>
            <textarea
              rows={3}
              maxLength={2000}
              value={opportunityNotes[opp.id] ?? opp.notes ?? ""}
              onChange={(event) => setOpportunityNotes((prev) => ({ ...prev, [opp.id]: event.target.value }))}
              placeholder="Track contacts, questions, or next steps…"
              aria-label={`Personal notes for ${opp.title}`}
              className="mt-2 w-full rounded-lg border border-stone-200 bg-white px-3 py-2 text-xs text-stone-800 outline-none focus:border-orange-400 focus:ring-2 focus:ring-orange-100"
            />
            <div className="mt-1 flex items-center justify-between gap-2">
              <span className="text-[10px] text-stone-400">
                {(opportunityNotes[opp.id] ?? opp.notes ?? "").length}/2000
              </span>
              <button
                type="button"
                disabled={(opportunityNotes[opp.id] ?? opp.notes ?? "") === (opp.notes ?? "")}
                onClick={() => handleSaveOpportunityNotes(opp)}
                className="rounded-md bg-stone-800 px-2.5 py-1 text-[11px] font-semibold text-white transition hover:bg-stone-700 disabled:cursor-not-allowed disabled:opacity-40"
              >
                Save notes
              </button>
            </div>
          </details>

          {editingDeadlineId === opp.id && (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <input
                type="date"
                value={deadlineDraft}
                onChange={(e) => setDeadlineDraft(e.target.value)}
                className="rounded-lg border border-stone-300 bg-white px-2.5 py-1.5 text-xs text-stone-800 outline-none focus:border-orange-500 focus:ring-2 focus:ring-orange-100"
              />
              <button
                type="button"
                onClick={() => handleSaveDeadline(opp.id)}
                className="rounded-lg bg-orange-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-orange-700"
              >
                Save date
              </button>
              <button
                type="button"
                onClick={() => setEditingDeadlineId(null)}
                className="rounded-lg border border-stone-200 bg-white px-3 py-1.5 text-xs font-medium text-stone-600 hover:bg-stone-50"
              >
                Cancel
              </button>
            </div>
          )}
        </div>
      </div>

      <div className="flex shrink-0 flex-wrap gap-2 sm:justify-end">
        {opp.status === "accepted" && (
          <button
            type="button"
            onClick={() => openEmailDraft(opp)}
            className="rounded-lg border border-orange-200 bg-white px-3 py-1.5 text-xs font-semibold text-orange-800 transition hover:bg-orange-50"
          >
            Draft email
          </button>
        )}
        <button
          type="button"
          aria-label={opp.is_favorite ? `Remove ${opp.title} from saved` : `Save ${opp.title}`}
          aria-pressed={opp.is_favorite}
          onClick={() => handleFavoriteToggle(opp)}
          className={`rounded-lg border px-3 py-1.5 text-xs font-semibold transition ${
            opp.is_favorite
              ? "border-amber-200 bg-amber-50 text-amber-800 hover:bg-amber-100"
              : "border-stone-200 bg-white text-stone-600 hover:border-amber-200 hover:bg-amber-50"
          }`}
        >
          {opp.is_favorite ? "★ Saved" : "☆ Save"}
        </button>
        <button
          type="button"
          onClick={() => {
            setEditingDeadlineId(opp.id);
            setDeadlineDraft(opp.deadline ?? "");
          }}
          className="rounded-lg border border-stone-200 bg-white px-3 py-1.5 text-xs font-medium text-stone-700 transition hover:border-orange-200 hover:bg-orange-50/60 hover:text-orange-700"
        >
          Fix deadline
        </button>
        {opp.status !== "accepted" && (
          <button
            type="button"
            onClick={() => handleStatusChange(opp, "accepted")}
            className="rounded-lg bg-orange-600 px-3 py-1.5 text-xs font-semibold text-white shadow-xs transition hover:bg-orange-700"
          >
            Accept
          </button>
        )}
        {opp.status !== "skipped" && (
          <button
            type="button"
            onClick={() => handleStatusChange(opp, "skipped")}
            className="rounded-lg border border-stone-200 bg-white px-3 py-1.5 text-xs font-medium text-stone-600 transition hover:bg-stone-50"
          >
            Skip
          </button>
        )}
      </div>
    </article>
  );

  const searchesStarted = searchStatus?.run?.searches_used ?? 0;
  const searchProgress = Math.min(94, Math.max(8, (searchesStarted / 8) * 94));

  return (
    <div className="min-h-screen bg-[#fffaf5]">
      <header className="sticky top-0 z-10 border-b border-orange-100 border-t-4 border-t-orange-500 bg-white/95 backdrop-blur-sm">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <BrandMark size="sm" />
            <div>
              <p className="text-lg font-bold leading-tight tracking-tight text-stone-900">
                Opp<span className="text-orange-600">Tracker</span>
              </p>
              <p className="text-xs text-stone-500">
                Last run: {formatLastRun(lastRunAt)}
                {searchStatus && (
                  <span className="ml-2">
                    · Searches today:{" "}
                    <span className="font-semibold text-orange-700">
                      {searchStatus.daily_searches_used}/{searchStatus.daily_searches_limit}
                    </span>
                  </span>
                )}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            {currentUser && (
              <span className="hidden rounded-full border border-orange-100 bg-orange-50 px-2.5 py-1 text-xs font-medium text-orange-800 sm:inline">
                {currentUser.name || currentUser.email}
              </span>
            )}
            <button
              type="button"
              onClick={handleSearchNow}
              disabled={
                startingSearch ||
                searchStatus?.status === "running" ||
                (searchStatus?.cooldown_seconds ?? 0) > 0
              }
              className="rounded-lg bg-gradient-to-r from-orange-500 to-orange-600 px-3.5 py-1.5 text-xs font-semibold text-white shadow-xs shadow-orange-200 transition hover:from-orange-600 hover:to-orange-700 disabled:cursor-not-allowed disabled:opacity-50"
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
              className="rounded-lg border border-stone-200 bg-white px-3 py-1.5 text-xs font-medium text-stone-700 transition hover:border-orange-200 hover:bg-orange-50/60 hover:text-orange-700"
            >
              Sign out
            </button>
          </div>
        </div>
        <nav className="mx-auto flex max-w-5xl gap-1.5 overflow-x-auto px-4 pb-2.5 sm:px-6">
          {availableTabs.map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setTab(id)}
              className={`whitespace-nowrap rounded-lg px-3.5 py-1.5 text-sm font-medium transition ${
                tab === id
                  ? "bg-orange-600 text-white shadow-xs shadow-orange-200"
                  : "text-stone-600 hover:bg-orange-50 hover:text-orange-700"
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

        {searchStatus?.status === "running" && (
          <div
            role="status"
            className="mb-5 overflow-hidden rounded-2xl border border-orange-200 bg-gradient-to-br from-orange-50 via-white to-amber-50 shadow-sm shadow-orange-950/[0.03]"
          >
            <div className="flex flex-wrap items-start gap-4 p-4 sm:p-5">
              <div className="relative mt-1 flex h-12 w-12 shrink-0 items-center justify-center" aria-hidden="true">
                <span className="absolute inset-0 rounded-full border border-orange-300/70 animate-ping motion-reduce:animate-none" />
                <span className="absolute inset-1 rounded-full border-2 border-orange-100 border-t-orange-600 animate-spin motion-reduce:animate-none" />
                <span className="h-2.5 w-2.5 rounded-full bg-orange-600 shadow-sm shadow-orange-400" />
              </div>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-sm font-bold text-stone-900">Finding opportunities that fit</h2>
                  <span className="rounded-full border border-orange-200 bg-white/80 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-orange-700">
                    Live discovery
                  </span>
                </div>
                <p className="mt-1 text-xs text-stone-600">
                  Searching current listings, checking fit, and adding matches as they pass review.
                </p>
                <div className="mt-3 h-2 overflow-hidden rounded-full bg-orange-100" role="progressbar" aria-label="Search query progress" aria-valuemin={0} aria-valuemax={8} aria-valuenow={Math.min(searchesStarted, 8)} aria-valuetext={`${searchesStarted} of 8 searches started`}>
                  <div
                    className="h-full rounded-full bg-gradient-to-r from-orange-400 via-orange-500 to-amber-500 transition-[width] duration-700 ease-out motion-reduce:transition-none"
                    style={{ width: `${searchProgress}%` }}
                  />
                </div>
                <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-stone-600">
                  <span><strong className="text-stone-900">{searchesStarted}</strong> searches started</span>
                  <span><strong className="text-stone-900">{searchStatus.run?.found ?? 0}</strong> listings found</span>
                  <span><strong className="text-stone-900">{searchStatus.run?.added ?? 0}</strong> added to shortlist</span>
                </div>
              </div>
            </div>
            <div className="flex items-start gap-2 border-t border-orange-100 bg-white/60 px-4 py-2.5 text-xs text-stone-600 sm:px-5">
              <span className="font-bold text-orange-600" aria-hidden="true">✦</span>
              <p key={searchTipIndex}>
                {SEARCH_TIPS[searchTipIndex]}
              </p>
              <span className="ml-auto shrink-0 text-[10px] font-medium text-stone-400">New matches appear below</span>
            </div>
          </div>
        )}

        {statusError && (
          <div
            role="alert"
            className="mb-4 flex items-center justify-between gap-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-2.5 text-xs font-medium text-amber-900"
          >
            <span>Status check issue: {statusError}</span>
            <button
              type="button"
              onClick={() =>
                api
                  .searchNowStatus()
                  .then((st) => {
                    setSearchStatus(st);
                    setStatusError(null);
                  })
                  .catch((err) =>
                    setStatusError(err instanceof Error ? err.message : "Status unavailable")
                  )
              }
              className="font-semibold underline"
            >
              Retry
            </button>
          </div>
        )}

        {searchStatus?.run && searchStatus.run.errors.length > 0 && (
          <details className="mb-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-2.5 text-xs text-amber-950">
            <summary className="cursor-pointer font-semibold">
              Latest run had {searchStatus.run.errors.length} failed search/listing{" "}
              {searchStatus.run.errors.length === 1 ? "error" : "errors"} (click to inspect)
            </summary>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-amber-900">
              {searchStatus.run.errors.map((errMsg, idx) => (
                <li key={idx} className="break-all">
                  {errMsg}
                </li>
              ))}
            </ul>
          </details>
        )}

        {tab === "shortlist" && (
          <div className="space-y-8">
            {dataError && (
              <div
                role="alert"
                className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-red-200 bg-red-50 px-5 py-4 text-sm text-red-800"
              >
                <div>
                  <p className="font-semibold">Could not load shortlist</p>
                  <p className="text-xs text-red-700">{dataError}</p>
                </div>
                <button
                  type="button"
                  onClick={loadAllData}
                  className="rounded-lg bg-red-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-red-700"
                >
                  Retry
                </button>
              </div>
            )}

            {!dataLoading && opportunities.length > 0 && (
              <section className="space-y-4 rounded-2xl border border-orange-100 bg-white p-4 shadow-sm shadow-orange-950/[0.03] sm:p-5">
                <div className="flex flex-wrap items-end justify-between gap-2">
                  <div>
                    <h2 className="text-sm font-semibold text-stone-900">Your opportunity pulse</h2>
                    <p className="mt-0.5 text-xs text-stone-500">A quick view of what needs attention.</p>
                  </div>
                  <span className="text-[11px] font-medium text-stone-400">Select a tile to filter</span>
                </div>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
                  {([
                    { key: "all", label: "Tracked", count: shortlistStats.tracked },
                    { key: "due-soon", label: "Due in 7 days", count: shortlistStats.dueSoon },
                    { key: "missing-docs", label: "Document gaps", count: shortlistStats.missingDocs },
                    { key: "accepted", label: "Accepted", count: shortlistStats.accepted },
                    { key: "favorites", label: "Saved", count: shortlistStats.favorites },
                  ] as const).map((item) => (
                    <button
                      key={item.key}
                      type="button"
                      aria-pressed={shortlistFilter === item.key}
                      onClick={() => setShortlistFilter(item.key)}
                      className={`rounded-xl border px-3 py-2.5 text-left transition ${
                        shortlistFilter === item.key
                          ? "border-orange-300 bg-orange-50 ring-1 ring-inset ring-orange-200"
                          : "border-stone-200 bg-white hover:border-orange-200 hover:bg-orange-50/50"
                      }`}
                    >
                      <span className="block text-xl font-bold leading-none text-stone-900">{item.count}</span>
                      <span className="mt-1 block text-[11px] font-medium text-stone-500">{item.label}</span>
                    </button>
                  ))}
                </div>
                <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_190px_auto]">
                  <label className="sr-only" htmlFor="shortlist-search">Search opportunities</label>
                  <input
                    id="shortlist-search"
                    type="search"
                    value={shortlistQuery}
                    onChange={(event) => setShortlistQuery(event.target.value)}
                    placeholder="Search by title, type, or link"
                    className={inputClass}
                  />
                  <label className="sr-only" htmlFor="shortlist-sort">Sort opportunities</label>
                  <select
                    id="shortlist-sort"
                    value={shortlistSort}
                    onChange={(event) => setShortlistSort(event.target.value as ShortlistSort)}
                    className={inputClass}
                  >
                    <option value="recommended">Sort: Recommended</option>
                    <option value="deadline">Sort: Deadline soonest</option>
                    <option value="score">Sort: Best match</option>
                    <option value="recent">Sort: Recently updated</option>
                  </select>
                  <button
                    type="button"
                    onClick={handleExportCsv}
                    className="rounded-xl border border-orange-200 bg-orange-50 px-4 py-2.5 text-sm font-semibold text-orange-800 transition hover:bg-orange-100"
                  >
                    Export CSV
                  </button>
                </div>
              </section>
            )}

            {dataLoading && opportunities.length === 0 ? (
              <div className="rounded-2xl border border-orange-100 bg-white p-8 text-center text-sm text-stone-500">
                <span className="mr-2 inline-block h-2 w-2 animate-pulse rounded-full bg-orange-500" />
                Loading shortlist…
              </div>
            ) : (
              <>
                {visibleGroups.needsReview.length > 0 && (
                  <section className="space-y-3">
                    <div className="flex items-center gap-2">
                      <span className="h-2 w-2 rounded-full bg-amber-500" />
                      <h2 className="text-xs font-bold uppercase tracking-wider text-amber-800">
                        Needs review ({visibleGroups.needsReview.length})
                      </h2>
                    </div>
                    <div className="space-y-3">{visibleGroups.needsReview.map(renderOpportunityCard)}</div>
                  </section>
                )}

                <section className="space-y-3">
                  <div className="flex items-center gap-2">
                    <span className="h-2 w-2 rounded-full bg-orange-500" />
                    <h2 className="text-xs font-bold uppercase tracking-wider text-orange-700">
                      Shortlist ({visibleGroups.active.length})
                    </h2>
                  </div>
                  {visibleGroups.active.length === 0 ? (
                    <div className="rounded-2xl border border-dashed border-orange-200 bg-white p-8 text-center text-sm text-stone-500">
                      {shortlistQuery.trim() || shortlistFilter !== "all" ? (
                        <div className="space-y-2">
                          <p>No opportunities match these filters.</p>
                          <button
                            type="button"
                            onClick={() => {
                              setShortlistQuery("");
                              setShortlistFilter("all");
                            }}
                            className="font-semibold text-orange-700 hover:text-orange-800"
                          >
                            Clear filters
                          </button>
                        </div>
                      ) : dataError ? (
                        "Listings could not be displayed because loading failed."
                      ) : searchStatus?.status === "running" ? (
                        "Searching for opportunities now… new matches will appear automatically."
                      ) : (
                        <>
                          No active opportunities yet. Use{" "}
                          <strong className="text-orange-700">Add listing</strong> to paste a link or click{" "}
                          <strong className="text-orange-700">Search now</strong>.
                        </>
                      )}
                    </div>
                  ) : (
                    <div className="space-y-3">{visibleGroups.active.map(renderOpportunityCard)}</div>
                  )}
                </section>

                {(visibleGroups.skipped.length > 0 || visibleGroups.closed.length > 0) && (
                  <section className="space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h2 className="text-xs font-bold uppercase tracking-wider text-stone-500">
                        Skipped ({visibleGroups.skipped.length})
                        {showClosed ? ` · Closed (${visibleGroups.closed.length})` : ""}
                      </h2>
                      {visibleGroups.closed.length > 0 && (
                        <button
                          type="button"
                          onClick={() => setShowClosed((prev) => !prev)}
                          className="rounded-lg border border-orange-200 bg-white px-3 py-1 text-xs font-medium text-orange-700 transition hover:bg-orange-50"
                        >
                          {showClosed ? "Hide closed" : `Show closed (${visibleGroups.closed.length})`}
                        </button>
                      )}
                    </div>
                    {(visibleGroups.skipped.length > 0 || showClosed) && (
                      <div className="space-y-3 opacity-85">
                        {visibleGroups.skipped.map(renderOpportunityCard)}
                        {showClosed && visibleGroups.closed.map(renderOpportunityCard)}
                      </div>
                    )}
                  </section>
                )}
              </>
            )}
          </div>
        )}

        {tab === "approvals" && (
          <section className="space-y-4">
            <div className="flex items-center gap-2">
              <span className="h-2 w-2 rounded-full bg-orange-500" />
              <h2 className="text-xs font-bold uppercase tracking-wider text-orange-700">
                Calendar Approvals
              </h2>
            </div>
            {actionsError && (
              <div
                role="alert"
                className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-medium text-red-700"
              >
                {actionsError}
              </div>
            )}
            {actions.length === 0 ? (
              <div className="rounded-2xl border border-dashed border-orange-200 bg-white p-8 text-center text-sm text-stone-500">
                No calendar proposals waiting yet. Accept an opportunity with a deadline to propose 4 reminder events.
              </div>
            ) : (
              actions.map((action) => (
                <article
                  key={action.id}
                  className="space-y-4 rounded-2xl border border-orange-100 bg-white p-5 shadow-sm shadow-orange-950/[0.03]"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-base font-semibold text-stone-900">
                      {action.opportunity_title || "Opportunity"}
                    </h3>
                    <span
                      className={`rounded-full px-2.5 py-0.5 text-xs font-semibold capitalize ${
                        action.state === "approved" || action.state === "edited"
                          ? "bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-200/80"
                          : action.state === "rejected"
                            ? "bg-stone-100 text-stone-600"
                            : "bg-orange-50 text-orange-700 ring-1 ring-inset ring-orange-200/80"
                      }`}
                    >
                      {action.state}
                    </span>
                  </div>
                  <ul className="grid gap-2 sm:grid-cols-2">
                    {action.proposed_events.map((ev, idx) => (
                      <li
                        key={`${action.id}-${idx}`}
                        className="rounded-xl border border-orange-100 bg-orange-50/40 px-3 py-2.5 text-xs text-stone-700"
                      >
                        <p className="font-semibold text-stone-900">{ev.summary}</p>
                        <p className="mt-0.5 text-stone-500">{ev.date} (all-day)</p>
                      </li>
                    ))}
                  </ul>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-stone-600">
                      Preparation note
                    </label>
                    <textarea
                      rows={2}
                      value={noteDrafts[action.id] ?? action.note}
                      onChange={(e) =>
                        setNoteDrafts((prev) => ({ ...prev, [action.id]: e.target.value }))
                      }
                      disabled={action.state !== "pending"}
                      className="w-full rounded-xl border border-stone-200 bg-white px-3 py-2 text-sm text-stone-800 outline-none transition focus:border-orange-500 focus:ring-2 focus:ring-orange-100 disabled:bg-stone-50"
                    />
                  </div>
                  {action.state === "pending" && (
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={() => handleDecision(action, "approve")}
                        className="rounded-lg bg-orange-600 px-4 py-2 text-xs font-semibold text-white shadow-xs transition hover:bg-orange-700"
                      >
                        Approve & add 4 events
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDecision(action, "edit")}
                        className="rounded-lg border border-orange-200 bg-orange-50/50 px-4 py-2 text-xs font-semibold text-orange-700 transition hover:bg-orange-100/70"
                      >
                        Save note & approve
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDecision(action, "reject")}
                        className="rounded-lg border border-stone-200 bg-white px-4 py-2 text-xs font-medium text-stone-600 transition hover:bg-stone-50"
                      >
                        Reject
                      </button>
                    </div>
                  )}
                  {action.calendar_event_ids.length > 0 && (
                    <p className="text-xs font-medium text-emerald-700">
                      Synced {action.calendar_event_ids.length} calendar event(s).
                    </p>
                  )}
                </article>
              ))
            )}
          </section>
        )}

        {tab === "add" && (
          <section className="mx-auto max-w-2xl overflow-hidden rounded-2xl border border-orange-100 bg-white shadow-sm shadow-orange-950/[0.03]">
            <div className="border-b border-orange-100 bg-orange-50/40 px-6 py-4">
              <h2 className="text-lg font-semibold text-stone-900">Add a listing</h2>
              <p className="mt-0.5 text-sm text-stone-500">
                Paste a public link or copy the listing text. OppTracker extracts details and scores it against your profile.
              </p>
            </div>
            <form onSubmit={handleAddListing} className="space-y-4 p-6">
              <div>
                <label htmlFor="listing-url" className="mb-1.5 block text-sm font-medium text-stone-700">
                  Listing URL
                </label>
                <input
                  id="listing-url"
                  type="url"
                  value={listingUrl}
                  onChange={(e) => setListingUrl(e.target.value)}
                  placeholder="https://example.org/fellowship"
                  className={inputClass}
                />
              </div>
              <div>
                <label htmlFor="listing-text" className="mb-1.5 block text-sm font-medium text-stone-700">
                  Or paste listing text
                </label>
                <textarea
                  id="listing-text"
                  rows={6}
                  value={listingText}
                  onChange={(e) => setListingText(e.target.value)}
                  placeholder="Paste eligibility, deadline, and required documents…"
                  className={inputClass}
                />
              </div>
              <button
                type="submit"
                disabled={adding}
                className="rounded-xl bg-gradient-to-r from-orange-500 to-orange-600 px-5 py-2.5 text-sm font-semibold text-white shadow-sm shadow-orange-200 transition hover:from-orange-600 hover:to-orange-700 disabled:opacity-60"
              >
                {adding ? "Extracting…" : "Extract & score listing"}
              </button>
            </form>
          </section>
        )}

        {tab === "profile" && (
          <section className="mx-auto max-w-2xl overflow-hidden rounded-2xl border border-orange-100 bg-white shadow-sm shadow-orange-950/[0.03]">
            <div className="border-b border-orange-100 bg-orange-50/40 px-6 py-4">
              <h2 className="text-lg font-semibold text-stone-900">Student Profile</h2>
              <p className="mt-0.5 text-sm text-stone-500">
                Used for eligibility checks, scoring, and document readiness. Never send name or contact details here.
              </p>
            </div>
            <div className="p-6">
              <form onSubmit={handleSaveProfile} className="grid gap-4 sm:grid-cols-2">
                <div className="sm:col-span-2">
                  <label className="mb-1.5 block text-sm font-medium text-stone-700">Degree</label>
                  <input
                    value={degree}
                    onChange={(e) => setDegree(e.target.value)}
                    placeholder="BS Computer Science"
                    className={inputClass}
                  />
                </div>
                <div>
                  <label className="mb-1.5 block text-sm font-medium text-stone-700">Semester</label>
                  <input
                    type="number"
                    min={1}
                    max={16}
                    value={semester}
                    onChange={(e) => setSemester(e.target.value)}
                    className={inputClass}
                  />
                </div>
                <div>
                  <label className="mb-1.5 block text-sm font-medium text-stone-700">CGPA</label>
                  <input
                    type="number"
                    step="0.01"
                    min={0}
                    max={4}
                    value={cgpa}
                    onChange={(e) => setCgpa(e.target.value)}
                    placeholder="3.60"
                    className={inputClass}
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="mb-1.5 block text-sm font-medium text-stone-700">Nationality</label>
                  <input
                    value={nationality}
                    onChange={(e) => setNationality(e.target.value)}
                    placeholder="Pakistan"
                    className={inputClass}
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="mb-1.5 block text-sm font-medium text-stone-700">
                    Skills (comma-separated)
                  </label>
                  <input
                    value={skillsText}
                    onChange={(e) => setSkillsText(e.target.value)}
                    placeholder="Python, React, FastAPI, Machine Learning"
                    className={inputClass}
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="mb-1.5 block text-sm font-medium text-stone-700">
                    Interests (comma-separated)
                  </label>
                  <input
                    value={interestsText}
                    onChange={(e) => setInterestsText(e.target.value)}
                    placeholder="AI Systems, Research, Distributed Systems"
                    className={inputClass}
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="mb-1.5 block text-sm font-medium text-stone-700">
                    Target countries (comma-separated)
                  </label>
                  <input
                    value={countriesText}
                    onChange={(e) => setCountriesText(e.target.value)}
                    placeholder="Germany, UK, Switzerland, Remote"
                    className={inputClass}
                  />
                </div>
                <div className="sm:col-span-2 space-y-3 rounded-xl border border-orange-200/80 bg-orange-50/50 p-4">
                  <label className="flex items-center gap-2.5 text-sm font-medium text-stone-800">
                    <input
                      type="checkbox"
                      checked={emailRemindersEnabled}
                      onChange={(e) => setEmailRemindersEnabled(e.target.checked)}
                      className="h-4 w-4 rounded border-stone-300 accent-orange-600"
                    />
                    Email me deadline reminders (7, 3, and 1 days before for accepted & approved items)
                  </label>
                  <input
                    type="email"
                    value={reminderEmail}
                    onChange={(e) => setReminderEmail(e.target.value)}
                    placeholder="Your email (must match ALERT_EMAIL)"
                    className={inputClass}
                  />
                </div>
                <div className="sm:col-span-2 flex items-center gap-3 pt-1">
                  <button
                    type="submit"
                    disabled={savingProfile}
                    className="rounded-xl bg-gradient-to-r from-orange-500 to-orange-600 px-5 py-2.5 text-sm font-semibold text-white shadow-sm shadow-orange-200 transition hover:from-orange-600 hover:to-orange-700 disabled:opacity-60"
                  >
                    {savingProfile ? "Saving…" : "Save profile"}
                  </button>
                  {profile?.updated_at && (
                    <span className="text-xs text-stone-500">
                      Updated {formatLastRun(profile.updated_at)}
                    </span>
                  )}
                </div>
              </form>

              <div className="mt-8 border-t border-orange-100 pt-6">
                <h3 className="text-base font-semibold text-stone-900">
                  Uploaded Documents (PDF only, max 2 MB)
                </h3>
                <p className="mt-1 text-xs text-stone-500">
                  Stored in Neon Postgres. Document contents are never sent to Groq.
                </p>
                <form onSubmit={handleUploadDocument} className="mt-4 grid gap-3 sm:grid-cols-4">
                  <select
                    value={docType}
                    onChange={(e) => setDocType(e.target.value)}
                    className="rounded-xl border border-stone-300 bg-white px-3 py-2 text-sm outline-none focus:border-orange-500 focus:ring-2 focus:ring-orange-100"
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
                    className="rounded-xl border border-stone-300 bg-white px-3 py-2 text-sm outline-none focus:border-orange-500 focus:ring-2 focus:ring-orange-100"
                    aria-label="Issue date"
                  />
                  <input
                    type="file"
                    accept="application/pdf,.pdf"
                    onChange={(e) => setDocFile(e.target.files?.[0] ?? null)}
                    className="text-xs text-stone-600 file:mr-2 file:rounded-lg file:border-0 file:bg-orange-50 file:px-3 file:py-2 file:text-xs file:font-semibold file:text-orange-700 hover:file:bg-orange-100"
                  />
                  <button
                    type="submit"
                    disabled={uploadingDoc}
                    className="rounded-xl bg-orange-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-orange-700 disabled:opacity-60"
                  >
                    {uploadingDoc ? "Uploading…" : "Upload PDF"}
                  </button>
                </form>

                <ul className="mt-4 space-y-2">
                  {docsError ? (
                    <li role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
                      {docsError}
                    </li>
                  ) : documents.length === 0 ? (
                    <li className="text-xs text-stone-500">No documents uploaded yet.</li>
                  ) : (
                    documents.map((doc) => (
                      <li
                        key={doc.id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-orange-100 bg-orange-50/30 px-3.5 py-2.5 text-xs"
                      >
                        <div>
                          <span className="font-semibold capitalize text-stone-900">{doc.doc_type}</span>
                          <span className="ml-2 text-stone-600">{doc.filename}</span>
                          <span className="ml-2 text-stone-400">
                            ({Math.round(doc.size_bytes / 1024)} KB)
                          </span>
                          {doc.issued_date && (
                            <span className="ml-2 text-stone-500">Issued {doc.issued_date}</span>
                          )}
                          {!doc.is_readable && (
                            <span className="ml-2 rounded bg-red-50 px-1.5 py-0.5 font-medium text-red-700">
                              {doc.read_error || "Unreadable"}
                            </span>
                          )}
                        </div>
                        <div className="flex gap-3">
                          <label className="cursor-pointer font-semibold text-orange-700 hover:underline">
                            Replace
                            <input
                              type="file"
                              accept="application/pdf,.pdf"
                              className="sr-only"
                              disabled={uploadingDoc}
                              onChange={(event) => {
                                const file = event.target.files?.[0];
                                if (file) void handleReplaceDocument(doc.id, file);
                                event.currentTarget.value = "";
                              }}
                            />
                          </label>
                          <a
                            href={`/api/documents/${doc.id}/download`}
                            className="font-semibold text-orange-700 hover:underline"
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
            </div>
          </section>
        )}
        {tab === "accounts" && profile?.is_owner && (
          <section className="space-y-5">
            <div>
              <p className="text-xs font-bold uppercase tracking-widest text-orange-600">Workspace owner</p>
              <h1 className="mt-1 text-2xl font-bold tracking-tight text-stone-900">Accounts</h1>
              <p className="mt-1 text-sm text-stone-600">Provision student access and assign each account its own Google Calendar.</p>
            </div>
            <form onSubmit={handleCreateAccount} className="grid gap-3 rounded-2xl border border-orange-100 bg-white p-5 shadow-sm sm:grid-cols-2">
              <label className="space-y-1 text-sm font-medium text-stone-700">Student email
                <input type="email" required value={newAccountEmail} onChange={(event) => setNewAccountEmail(event.target.value)} className={inputClass} autoComplete="off" />
              </label>
              <label className="space-y-1 text-sm font-medium text-stone-700">Name
                <input value={newAccountName} onChange={(event) => setNewAccountName(event.target.value)} className={inputClass} autoComplete="off" />
              </label>
              <label className="space-y-1 text-sm font-medium text-stone-700">Temporary password
                <input type="password" required minLength={8} value={newAccountPassword} onChange={(event) => setNewAccountPassword(event.target.value)} className={inputClass} autoComplete="new-password" />
              </label>
              <label className="space-y-1 text-sm font-medium text-stone-700">Calendar ID (optional)
                <input value={newAccountCalendar} onChange={(event) => setNewAccountCalendar(event.target.value)} className={inputClass} placeholder="student-calendar@group.calendar.google.com" />
              </label>
              <p className="text-xs text-stone-500 sm:col-span-2">Share the temporary password privately. Calendar IDs must be unique and shared with the Google service account.</p>
              {adminError && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700 sm:col-span-2">{adminError}</p>}
              <button type="submit" disabled={creatingAccount} className="w-fit rounded-xl bg-orange-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-orange-700 disabled:opacity-60">
                {creatingAccount ? "Creating…" : "Create student account"}
              </button>
            </form>
            <div className="overflow-hidden rounded-2xl border border-orange-100 bg-white">
              <div className="border-b border-orange-100 px-5 py-4"><h2 className="font-semibold text-stone-900">Workspace members</h2></div>
              {adminError && adminAccounts.length === 0 ? (
                <p role="alert" className="px-5 py-4 text-sm text-red-700">{adminError}</p>
              ) : adminAccounts.length === 0 ? (
                <p className="px-5 py-4 text-sm text-stone-500">No accounts found.</p>
              ) : (
                <ul className="divide-y divide-orange-100">
                  {adminAccounts.map((account) => (
                    <li key={account.id} className="grid gap-3 px-5 py-4 sm:grid-cols-[minmax(0,1fr)_minmax(18rem,1fr)_auto] sm:items-center">
                      <div className="min-w-0">
                        <p className="truncate text-sm font-semibold text-stone-900">{account.name || account.email}</p>
                        <p className="truncate text-xs text-stone-500">{account.email} · {account.role}{account.is_active ? " · active" : " · disabled"}</p>
                      </div>
                      <label className="space-y-1 text-xs font-medium text-stone-600">Calendar ID
                        <input value={calendarDrafts[account.id] ?? account.calendar_id ?? ""} onChange={(event) => setCalendarDrafts((drafts) => ({ ...drafts, [account.id]: event.target.value }))} className={inputClass} placeholder="Not assigned" />
                      </label>
                      <button type="button" onClick={() => void handleAssignCalendar(account.id)} className="rounded-lg border border-orange-200 bg-orange-50 px-3 py-2 text-xs font-semibold text-orange-800 hover:bg-orange-100">Save calendar</button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
