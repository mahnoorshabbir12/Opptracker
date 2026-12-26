import { ReactNode, useEffect, useRef, useState } from "react";

interface LandingPageProps {
  onLogin: () => void;
  onSignup: () => void;
}

function BrandMark({ size = "sm" }: { size?: "sm" | "md" }) {
  const box = size === "sm" ? "h-8 w-8 rounded-lg" : "h-10 w-10 rounded-xl";
  const icon = size === "sm" ? "h-4 w-4" : "h-5 w-5";
  return (
    <span
      className={`inline-flex shrink-0 items-center justify-center bg-gradient-to-br from-orange-500 to-orange-600 text-white shadow-sm shadow-orange-200 ${box}`}
      aria-hidden="true"
    >
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.25"
        strokeLinecap="round"
        strokeLinejoin="round"
        className={icon}
      >
        <circle cx="12" cy="12" r="8" />
        <polygon points="10 10 16 8 14 14 8 16 10 10" fill="currentColor" fillOpacity="0.25" />
      </svg>
    </span>
  );
}

function Reveal({
  children,
  className = "",
  delayMs = 0,
}: {
  children: ReactNode;
  className?: string;
  delayMs?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (typeof IntersectionObserver === "undefined") {
      setVisible(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { threshold: 0.12 }
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  return (
    <div
      ref={ref}
      style={{ transitionDelay: `${delayMs}ms` }}
      className={`reveal ${visible ? "is-visible" : ""} ${className}`}
    >
      {children}
    </div>
  );
}

const STEPS = [
  {
    num: "01",
    title: "Discover listings",
    body: "Daily automated search, manual Search now, pasted links, or forwarded emails from an allowlisted inbox—automatically filtering out social posts, videos, and expired rounds.",
  },
  {
    num: "02",
    title: "Check eligibility",
    body: "Deterministic code checks degree equivalents, CGPA, nationality, and work-rights wording. Anything unclear goes to Needs review instead of being dropped or guessed.",
  },
  {
    num: "03",
    title: "Score & track readiness",
    body: "Every listing receives a transparent 0–100 score combining deadline closeness, skill fit, and which PDF documents you already have ready.",
  },
  {
    num: "04",
    title: "Approve & get reminded",
    body: "Nothing touches your calendar or inbox until you approve it. Approved items create 4 all-day reminders (7, 3, 1 days before and on the deadline).",
  },
];

const FEATURES = [
  {
    tag: "Discovery",
    title: "Smart 2027-cycle search",
    body: "Focuses on specific, open opportunity pages from official institutions and ATS portals while blocking YouTube, Instagram, Facebook, and blog roundups.",
  },
  {
    tag: "Controls",
    title: "Search now with fair quotas",
    body: "Trigger a fresh search anytime with a 1-hour cooldown, live status updates, and shared daily budgets persisted in Postgres.",
  },
  {
    tag: "Readiness",
    title: "Private PDF document vault",
    body: "Upload, replace, and download PDFs (max 2 MB) stored in Postgres. Flags corrupt, locked, or expired files—without ever sending file contents to an LLM.",
  },
  {
    tag: "Approvals",
    title: "Pause-and-resume calendar sync",
    body: "Built on LangGraph interrupt() persisted in Postgres. Edit notes, reject proposals, or approve across restarts—stored event IDs prevent duplicates.",
  },
  {
    tag: "Reminders",
    title: "Opt-in email alerts",
    body: "Turn on email reminders in your profile to receive 7, 3, and 1-day alerts only for accepted and approved items via Resend HTTP API with idempotency keys.",
  },
  {
    tag: "Inbox",
    title: "Forwarded-only IMAP reader",
    body: "Connect a dedicated inbox using server-side FROM allowlist search and BODY.PEEK[] so unrelated mail is never downloaded, read, moved, or deleted.",
  },
];

const FAQS = [
  {
    q: "Will OppTracker ever apply for me or send emails to anyone else?",
    a: "Never. It only tracks deadlines, ranks opportunities, and sends reminders strictly to your own opted-in email address and your approved calendar.",
  },
  {
    q: "Are my PDF documents sent to Groq or any AI model?",
    a: "No. Uploaded PDFs are checked locally for magic bytes, 2 MB limit, and readability (including scanned PDFs). Only document types and issue dates are compared against listing requirements.",
  },
  {
    q: "What happens if a listing does not state a clear deadline?",
    a: "OppTracker never invents or guesses a deadline. Missing deadlines are saved under Needs review so you can inspect the page and enter the correct date yourself.",
  },
  {
    q: "Is my shortlist private from other accounts?",
    a: "Yes. Every registered user gets an isolated workspace with scrypt-hashed passwords and per-user scoping across profile, shortlist, approvals, and uploaded documents.",
  },
];

export default function LandingPage({ onLogin, onSignup }: LandingPageProps) {
  const [openFaq, setOpenFaq] = useState<number | null>(0);

  return (
    <div id="top" className="min-h-screen bg-[#fffaf5] text-stone-900">
      {/* Sticky Navigation */}
      <header className="sticky top-0 z-30 border-b border-orange-100 border-t-4 border-t-orange-500 bg-white/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-4 py-3 sm:px-6">
          <a href="#top" className="flex items-center gap-2.5">
            <BrandMark size="sm" />
            <span className="text-lg font-bold tracking-tight text-stone-900">
              Opp<span className="text-orange-600">Tracker</span>
            </span>
          </a>

          <nav className="hidden items-center gap-6 text-sm font-medium text-stone-600 md:flex">
            <a href="#how-it-works" className="transition hover:text-orange-600">
              How it works
            </a>
            <a href="#features" className="transition hover:text-orange-600">
              Features
            </a>
            <a href="#scoring" className="transition hover:text-orange-600">
              Scoring
            </a>
            <a href="#faq" className="transition hover:text-orange-600">
              FAQ
            </a>
          </nav>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onLogin}
              className="rounded-lg border border-orange-200 bg-white px-3.5 py-1.5 text-sm font-semibold text-orange-700 transition hover:bg-orange-50"
            >
              Log in
            </button>
            <button
              type="button"
              onClick={onSignup}
              className="rounded-lg bg-gradient-to-r from-orange-500 to-orange-600 px-3.5 py-1.5 text-sm font-semibold text-white shadow-sm shadow-orange-200 transition hover:from-orange-600 hover:to-orange-700"
            >
              Sign up
            </button>
          </div>
        </div>
      </header>

      {/* Hero Section */}
      <section className="relative overflow-hidden bg-gradient-to-b from-orange-50/80 via-[#fffaf5] to-white">
        <div
          className="animate-pulse-soft pointer-events-none absolute -top-24 right-0 h-80 w-80 rounded-full bg-orange-200/50 blur-3xl"
          aria-hidden="true"
        />
        <div
          className="animate-pulse-soft pointer-events-none absolute bottom-0 -left-20 h-64 w-64 rounded-full bg-amber-200/40 blur-3xl"
          aria-hidden="true"
        />

        <div className="relative mx-auto max-w-6xl px-4 pb-16 pt-14 sm:px-6 sm:pb-24 sm:pt-20">
          <div className="grid items-center gap-12 lg:grid-cols-12">
            <div className="lg:col-span-7">
              <span className="animate-fade-up inline-flex items-center gap-2 rounded-full border border-orange-200 bg-white px-3.5 py-1 text-xs font-semibold text-orange-700 shadow-xs">
                <span className="h-2 w-2 rounded-full bg-orange-500" />
                Built for students tracking 2027 deadlines
              </span>

              <h1 className="animate-fade-up delay-100 mt-5 text-4xl font-extrabold leading-[1.08] tracking-tight text-stone-900 sm:text-5xl lg:text-6xl">
                Never miss a{" "}
                <span className="bg-gradient-to-r from-orange-500 to-orange-600 bg-clip-text text-transparent">
                  scholarship
                </span>{" "}
                or{" "}
                <span className="bg-gradient-to-r from-orange-500 to-orange-600 bg-clip-text text-transparent">
                  internship
                </span>{" "}
                deadline.
              </h1>

              <p className="animate-fade-up delay-200 mt-5 max-w-xl text-base leading-relaxed text-stone-600 sm:text-lg">
                OppTracker discovers real opportunities, checks your eligibility, ranks every
                match by urgency and fit, and adds reminders to your calendar only after you
                approve.
              </p>

              <div className="animate-fade-up delay-300 mt-8 flex flex-wrap items-center gap-3">
                <button
                  type="button"
                  onClick={onSignup}
                  className="rounded-xl bg-gradient-to-r from-orange-500 to-orange-600 px-6 py-3 text-sm font-semibold text-white shadow-md shadow-orange-200 transition hover:-translate-y-0.5 hover:from-orange-600 hover:to-orange-700"
                >
                  Create free account
                </button>
                <button
                  type="button"
                  onClick={onLogin}
                  className="rounded-xl border border-stone-300 bg-white px-6 py-3 text-sm font-semibold text-stone-800 transition hover:-translate-y-0.5 hover:border-orange-300 hover:bg-orange-50/60 hover:text-orange-700"
                >
                  Log in
                </button>
                <a
                  href="#how-it-works"
                  className="px-3 py-2 text-sm font-semibold text-orange-700 transition hover:text-orange-800"
                >
                  See how it works ↓
                </a>
              </div>

              <p className="animate-fade-up delay-300 mt-4 text-xs text-stone-500">
                Private workspace per account · Approval-first reminders · Zero auto-applying
              </p>
            </div>

            <div className="animate-fade-up delay-200 lg:col-span-5">
              <div className="animate-float rounded-3xl border border-orange-100 bg-white p-5 shadow-2xl shadow-orange-950/[0.08]">
                <div className="mb-3 flex items-center justify-between text-xs font-semibold uppercase tracking-wider text-stone-400">
                  <span>Live shortlist preview</span>
                  <span className="text-orange-600">Score ranked</span>
                </div>
                <div className="space-y-3">
                  <div className="flex items-start gap-3.5 rounded-2xl border border-orange-100 bg-orange-50/50 p-3.5 transition hover:border-orange-200">
                    <div className="flex h-16 w-16 shrink-0 flex-col items-center justify-center rounded-xl bg-gradient-to-br from-orange-500 to-orange-600 text-white shadow-sm shadow-orange-200">
                      <span className="text-2xl font-bold leading-none">5</span>
                      <span className="mt-1 text-[10px] font-semibold uppercase tracking-wide">
                        days
                      </span>
                    </div>
                    <div className="min-w-0">
                      <div className="flex flex-wrap gap-1.5">
                        <span className="rounded-full bg-orange-100 px-2 py-0.5 text-[11px] font-semibold text-orange-800">
                          Urgent
                        </span>
                        <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-700">
                          Accepted
                        </span>
                      </div>
                      <p className="mt-1 text-sm font-semibold text-stone-900">
                        CERN openlab Summer Student Programme
                      </p>
                      <p className="mt-0.5 text-xs text-stone-500">Score 92/100 · All docs ready</p>
                    </div>
                  </div>

                  <div className="flex items-start gap-3.5 rounded-2xl border border-stone-200/80 bg-white p-3.5 transition hover:border-orange-200">
                    <div className="flex h-16 w-16 shrink-0 flex-col items-center justify-center rounded-xl border border-orange-200/80 bg-orange-50 text-orange-700">
                      <span className="text-2xl font-bold leading-none">21</span>
                      <span className="mt-1 text-[10px] font-semibold uppercase tracking-wide">
                        days
                      </span>
                    </div>
                    <div className="min-w-0">
                      <span className="rounded-full bg-orange-50 px-2 py-0.5 text-[11px] font-semibold text-orange-700">
                        Research
                      </span>
                      <p className="mt-1 text-sm font-semibold text-stone-900">
                        ETH Zurich Summer Research Fellowship
                      </p>
                      <p className="mt-0.5 text-xs text-stone-500">Score 78/100 · Missing: SOP</p>
                    </div>
                  </div>

                  <div className="flex items-center justify-between rounded-xl border border-emerald-200/70 bg-emerald-50/70 px-3.5 py-2.5 text-xs font-medium text-emerald-800">
                    <span>Approval queue paused</span>
                    <span>4 calendar events ready</span>
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Highlight Metrics Strip */}
          <div className="animate-fade-up delay-300 mt-14 grid grid-cols-2 gap-4 sm:grid-cols-4">
            {[
              ["100 pts", "Transparent ranking formula"],
              ["7 / 3 / 1d", "Deadline reminder cadence"],
              ["2 MB PDF", "Private Neon document vault"],
              ["100%", "Approval-first calendar sync"],
            ].map(([stat, label]) => (
              <div
                key={stat}
                className="rounded-2xl border border-orange-100 bg-white/90 px-4 py-4 text-center shadow-xs"
              >
                <p className="text-xl font-extrabold text-orange-600 sm:text-2xl">{stat}</p>
                <p className="mt-1 text-xs font-medium text-stone-600">{label}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* How It Works */}
      <section id="how-it-works" className="border-t border-orange-100 bg-white py-20">
        <div className="mx-auto max-w-6xl px-4 sm:px-6">
          <Reveal className="mx-auto max-w-2xl text-center">
            <p className="text-xs font-bold uppercase tracking-widest text-orange-600">
              How it works
            </p>
            <h2 className="mt-2 text-3xl font-extrabold tracking-tight text-stone-900 sm:text-4xl">
              From scattered links to a ranked action plan
            </h2>
            <p className="mt-3 text-base text-stone-600">
              Four clear steps keep your shortlist accurate, eligible, and completely under your
              control.
            </p>
          </Reveal>

          <div className="mt-12 grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
            {STEPS.map((step, idx) => (
              <Reveal key={step.num} delayMs={idx * 80}>
                <div className="h-full rounded-2xl border border-orange-100 bg-[#fffaf5] p-6 transition hover:-translate-y-1 hover:border-orange-200 hover:shadow-md hover:shadow-orange-950/[0.05]">
                  <span className="inline-flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-orange-500 to-orange-600 text-sm font-bold text-white shadow-xs">
                    {step.num}
                  </span>
                  <h3 className="mt-4 text-base font-bold text-stone-900">{step.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-stone-600">{step.body}</p>
                </div>
              </Reveal>
            ))}
          </div>
        </div>
      </section>

      {/* Features Grid */}
      <section id="features" className="border-t border-orange-100 bg-[#fffaf5] py-20">
        <div className="mx-auto max-w-6xl px-4 sm:px-6">
          <Reveal className="max-w-2xl">
            <p className="text-xs font-bold uppercase tracking-widest text-orange-600">Features</p>
            <h2 className="mt-2 text-3xl font-extrabold tracking-tight text-stone-900 sm:text-4xl">
              Everything you need for the 2027 application season
            </h2>
          </Reveal>

          <div className="mt-12 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
            {FEATURES.map((feat, idx) => (
              <Reveal key={feat.title} delayMs={(idx % 3) * 70}>
                <article className="h-full rounded-2xl border border-orange-100 bg-white p-6 shadow-sm shadow-orange-950/[0.03] transition hover:-translate-y-1 hover:border-orange-200 hover:shadow-md hover:shadow-orange-950/[0.06]">
                  <span className="inline-block rounded-full bg-orange-50 px-2.5 py-0.5 text-xs font-semibold text-orange-700 ring-1 ring-inset ring-orange-200/70">
                    {feat.tag}
                  </span>
                  <h3 className="mt-3 text-lg font-bold text-stone-900">{feat.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-stone-600">{feat.body}</p>
                </article>
              </Reveal>
            ))}
          </div>
        </div>
      </section>

      {/* Scoring Formula Spotlight */}
      <section id="scoring" className="border-t border-orange-100 bg-white py-20">
        <div className="mx-auto max-w-6xl px-4 sm:px-6">
          <div className="grid items-center gap-12 lg:grid-cols-12">
            <Reveal className="lg:col-span-5">
              <p className="text-xs font-bold uppercase tracking-widest text-orange-600">
                Transparent ranking
              </p>
              <h2 className="mt-2 text-3xl font-extrabold tracking-tight text-stone-900">
                No black-box rankings. Every point is explained.
              </h2>
              <p className="mt-4 text-sm leading-relaxed text-stone-600 sm:text-base">
                OppTracker scores each eligible listing deterministically out of 100 so the most
                urgent, relevant, and ready-to-submit applications always rise to the top.
              </p>
              <ul className="mt-6 space-y-2.5 text-sm text-stone-700">
                <li className="flex items-center gap-2.5">
                  <span className="h-2 w-2 rounded-full bg-orange-600" />
                  <span>Urgent if deadline is within 7 days or a required PDF is missing</span>
                </li>
                <li className="flex items-center gap-2.5">
                  <span className="h-2 w-2 rounded-full bg-orange-400" />
                  <span>Whole-word degree matching (BS never matches MBBS)</span>
                </li>
                <li className="flex items-center gap-2.5">
                  <span className="h-2 w-2 rounded-full bg-amber-500" />
                  <span>Expired opportunities are automatically closed and hidden</span>
                </li>
              </ul>
            </Reveal>

            <Reveal delayMs={120} className="lg:col-span-7">
              <div className="space-y-5 rounded-3xl border border-orange-100 bg-[#fffaf5] p-6 sm:p-8">
                <div>
                  <div className="mb-1.5 flex items-center justify-between text-sm font-semibold">
                    <span className="text-stone-900">Deadline closeness</span>
                    <span className="text-orange-600">40 pts</span>
                  </div>
                  <div className="h-3 overflow-hidden rounded-full bg-orange-100">
                    <div className="h-full w-4/5 rounded-full bg-gradient-to-r from-orange-500 to-orange-600" />
                  </div>
                  <p className="mt-1 text-xs text-stone-500">40 × max(0, 1 − days left / 60)</p>
                </div>

                <div>
                  <div className="mb-1.5 flex items-center justify-between text-sm font-semibold">
                    <span className="text-stone-900">Skills & interests fit</span>
                    <span className="text-orange-600">40 pts</span>
                  </div>
                  <div className="h-3 overflow-hidden rounded-full bg-orange-100">
                    <div className="h-full w-3/4 rounded-full bg-gradient-to-r from-amber-500 to-orange-500" />
                  </div>
                  <p className="mt-1 text-xs text-stone-500">40 × profile overlap + feedback nudge</p>
                </div>

                <div>
                  <div className="mb-1.5 flex items-center justify-between text-sm font-semibold">
                    <span className="text-stone-900">Document readiness</span>
                    <span className="text-orange-600">20 pts</span>
                  </div>
                  <div className="h-3 overflow-hidden rounded-full bg-orange-100">
                    <div className="h-full w-2/3 rounded-full bg-orange-400" />
                  </div>
                  <p className="mt-1 text-xs text-stone-500">20 × (1 − missing / required PDFs)</p>
                </div>
              </div>
            </Reveal>
          </div>
        </div>
      </section>

      {/* FAQ Accordion */}
      <section id="faq" className="border-t border-orange-100 bg-[#fffaf5] py-20">
        <div className="mx-auto max-w-3xl px-4 sm:px-6">
          <Reveal className="text-center">
            <p className="text-xs font-bold uppercase tracking-widest text-orange-600">FAQ</p>
            <h2 className="mt-2 text-3xl font-extrabold tracking-tight text-stone-900">
              Common questions
            </h2>
          </Reveal>

          <div className="mt-10 space-y-3">
            {FAQS.map((item, idx) => {
              const isOpen = openFaq === idx;
              return (
                <Reveal key={item.q} delayMs={idx * 60}>
                  <div className="overflow-hidden rounded-2xl border border-orange-100 bg-white shadow-xs">
                    <button
                      type="button"
                      onClick={() => setOpenFaq(isOpen ? null : idx)}
                      aria-expanded={isOpen}
                      className="flex w-full items-center justify-between gap-4 px-5 py-4 text-left text-sm font-semibold text-stone-900 transition hover:bg-orange-50/40"
                    >
                      <span>{item.q}</span>
                      <span
                        className={`shrink-0 text-orange-600 transition-transform duration-200 ${
                          isOpen ? "rotate-45" : ""
                        }`}
                      >
                        +
                      </span>
                    </button>
                    {isOpen && (
                      <div className="border-t border-orange-50 px-5 pb-4 pt-3 text-sm leading-relaxed text-stone-600">
                        {item.a}
                      </div>
                    )}
                  </div>
                </Reveal>
              );
            })}
          </div>
        </div>
      </section>

      {/* Final Call to Action */}
      <section className="px-4 py-16 sm:px-6">
        <Reveal>
          <div className="mx-auto max-w-5xl overflow-hidden rounded-3xl bg-gradient-to-r from-orange-500 via-orange-600 to-amber-600 px-6 py-12 text-center text-white shadow-xl shadow-orange-200/70 sm:px-12">
            <h2 className="text-3xl font-extrabold tracking-tight sm:text-4xl">
              Ready to organize your 2027 applications?
            </h2>
            <p className="mx-auto mt-3 max-w-xl text-sm text-orange-50 sm:text-base">
              Create your private workspace in seconds and start tracking deadlines with confidence.
            </p>
            <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
              <button
                type="button"
                onClick={onSignup}
                className="rounded-xl bg-white px-6 py-3 text-sm font-bold text-orange-600 shadow-sm transition hover:-translate-y-0.5 hover:bg-orange-50"
              >
                Create free account
              </button>
              <button
                type="button"
                onClick={onLogin}
                className="rounded-xl border border-white/50 bg-white/10 px-6 py-3 text-sm font-semibold text-white backdrop-blur-xs transition hover:-translate-y-0.5 hover:bg-white/20"
              >
                Log in
              </button>
            </div>
          </div>
        </Reveal>
      </section>

      {/* Footer */}
      <footer className="border-t border-orange-100 bg-white">
        <div className="mx-auto flex max-w-6xl flex-col items-center justify-between gap-4 px-4 py-6 text-xs text-stone-500 sm:flex-row sm:px-6">
          <div className="flex items-center gap-2">
            <BrandMark size="sm" />
            <span className="font-semibold text-stone-800">
              Opp<span className="text-orange-600">Tracker</span>
            </span>
            <span className="text-stone-400">· Opportunity & deadline tracker</span>
          </div>
          <div className="flex items-center gap-5">
            <a href="#how-it-works" className="hover:text-orange-600">
              How it works
            </a>
            <a href="#features" className="hover:text-orange-600">
              Features
            </a>
            <a href="#scoring" className="hover:text-orange-600">
              Scoring
            </a>
            <a href="#faq" className="hover:text-orange-600">
              FAQ
            </a>
            <a href="#top" className="font-semibold text-orange-600 hover:underline">
              Back to top ↑
            </a>
          </div>
        </div>
      </footer>
    </div>
  );
}
