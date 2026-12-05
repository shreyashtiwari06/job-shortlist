# Handover: job-shortlist tool (for Claude in a new account)

_Last updated: 27 Nov 2026._

Read this whole file before helping. It describes a working tool built for Shreyash and his friend Akanksha, how it runs, how the daily AI review is done, the rules learned so far, and what's planned next. Keep the same approach and tone: simple English, short, practical, honest about limits, no hype.

## 1. What the tool is

- **Repo (public):** https://github.com/shreyashtiwari06/job-shortlist (branch `main`)
- **Site (Vercel, static):** https://job-shortlist-jobs.vercel.app
- **Raw data files** (readable without login):
  - https://raw.githubusercontent.com/shreyashtiwari06/job-shortlist/main/jobs/data/jobs.json
  - https://raw.githubusercontent.com/shreyashtiwari06/job-shortlist/main/jobs/data/scored.json
  - https://raw.githubusercontent.com/shreyashtiwari06/job-shortlist/main/jobs/profiles.md
  - https://raw.githubusercontent.com/shreyashtiwari06/job-shortlist/main/jobs/config.json

Every night GitHub Actions runs `jobs/fetch_jobs.py`, which collects fresh jobs, filters them, gives each a keyword score, and saves a rolling 7-day list in `jobs/data/jobs.json`. Vercel redeploys the site when the repo changes. The AI review (score out of 10, verdict, reason, missing skills, ready message, resume points) is done by Claude in chat and saved in `jobs/data/scored.json`.

## 2. The three tabs (people and targets)

| Tab id | Person | Roles | Cities |
|---|---|---|---|
| `shreyash-networking` | Shreyash | Network software, SD-WAN, network automation, VPN/security software | Noida, Gurugram, Delhi, Bengaluru, Pune, remote/hybrid |
| `shreyash-backend` | Shreyash | Python backend (FastAPI/Django/asyncio/Kafka) | same |
| `akanksha-java` | Akanksha | Java / Spring Boot backend, microservices | Gurugram, Noida, Delhi, Bengaluru, remote/hybrid |

Both have about **3 years** of experience. Search range is 2–4 years. Full profiles (strengths, skills, gaps; no contact details because the repo is public) are in `jobs/profiles.md`. Always read it before reviewing.

## 3. Files in the repo

| File | What it is |
|---|---|
| `index.html` | The whole site: home page (dark header, 3 cards with match meter and top 3) and shortlist pages (cards with score badge, tags, verdict, Application kit, status dropdown). Statuses are saved in the viewer's browser (localStorage). |
| `jobs/config.json` | Per-tab search terms, cities, experience, keywords, title filters, Instahyre/Hirist settings and caps |
| `jobs/profiles.md` | Profiles used for the AI review |
| `jobs/fetch_jobs.py` | Daily script |
| `jobs/requirements.txt` | `python-jobspy==1.4.1`, `apify-client==3.5.0` (Hunter is called with Python's built-in urllib) |
| `jobs/data/jobs.json` | Jobs written by the bot (do not edit by hand) |
| `jobs/data/scored.json` | AI reviews (Claude writes this) |
| `.github/workflows/daily-jobs.yml` | Night schedule, skip-if-recent guard, save step |
| `vercel.json`, `.vercelignore` | Make Vercel treat the site as static (Root Directory must be the repo top, `./`) |

## 4. Sources and cost

- **LinkedIn + Indeed:** JobSpy (free). LinkedIn sometimes returns 429; the script waits 65 s and retries LinkedIn once for that city.
- **Naukri, Instahyre, Hirist:** Apify actors `chronometrica/naukri-jobs-scraper`, `cprussin/instahyre-jobs`, `cprussin/hirist-iimjobs-jobs`. Public listings only, no logins. Instahyre and Hirist run in monitor mode (only new listings are returned and charged). Instahyre gives no descriptions (scored on title + skills).
- **Apify tokens** are GitHub secrets `APIFY_TOKEN_SHREYASH` and `APIFY_TOKEN_AKANKSHA` (one free account each, $5/month credit). Expected cost: about $4/month for Shreyash, about $2.70 for Akanksha.
- Max **25 new jobs per tab per run** (`max_new_per_tab_per_day`). Jobs are kept 7 days.

## 4b. Recruiter contacts (LinkedIn) and email finding

- An extra Apify run per tab (`coregent/linkedin-jobs-scraper`, about $0.001 per job, max 15 per tab per night, public pages only, no login) returns LinkedIn jobs **with the recruiter's name, title and LinkedIn profile** when LinkedIn shows one (roughly 1 in 5 postings), plus any email printed in the description. It remembers delivered jobs for 30 days, so repeats aren't charged. These rows are added first so they win duplicate checks against JobSpy's LinkedIn rows.
- **Email finding is switched OFF at the user's request** (`settings.hunter.enabled: false`). Don't turn it back on unless they ask. The code remains: Apify actor `coregent/work-email-finder` (uses Hunter.io's index; no Hunter account needed, because Hunter's own sign-up rejects personal Gmail addresses). For new jobs with a named recruiter and keyword score ≥ 65, the script looks up the email by the recruiter's LinkedIn URL (or name + company), max 2 per person per run and 20 per month (`settings.hunter` in `config.json`; usage in `jobs.json` → `hunter_usage`; each run capped at $0.20). Charged only when an email is found. Kept only if `isVerified`, or if actually seen online (`emailSourceType` "found", `sourceCount` > 0) with confidence ≥ 80; pattern-guessed addresses are ignored.
- Job fields: `recruiter_name`, `recruiter_title`, `recruiter_url`, `recruiter_email`, `recruiter_email_score`, `emails`.
- On the site, cards show the recruiter, a **"Message recruiter on LinkedIn"** button (copies the message with the recruiter's first name, opens their profile) and an **"Email recruiter"** button (opens Gmail compose with to, subject "Application: {title} - {full name}" and the message; the user attaches the CV, or set `cv_link` per tab in `config.json` to include a resume link instead).
- Suggested habit: 5–10 recruiter emails a day at most, from personal Gmail.

## 4c. LinkedIn hiring posts tabs (added 5 Dec 2026)

Tabs with `"kind": "posts"` in `config.json` collect public LinkedIn posts ("We're hiring ... send your CV to ...") automatically:
- Source: Apify `harvestapi/linkedin-post-search` (no LinkedIn login), `settings.linkedin_posts`: past 24h, newest first, `max_posts_per_query` 5 × the tab's `post_queries` (5 queries → 25 posts/day, about $1.50/month at $2 per 1,000), hard cap per run.
- `fetch_jobs.py` → `post_to_row()` turns a post into a job row: role pulled from the text ("Hiring post" if none), company from the author's headline, author as recruiter, emails pulled from the text, source "LinkedIn post". `score_post()` keeps only real hiring posts and drops job-seeker posts, off-stack posts (`post_must_have_any`), experience outside the base tab's range, and posts that only name other cities. Scoring uses the **base tab's** keywords (`base_tab`).
- **Trust check** (`post_trust()`), points: work email matching the company +3 (agency's own email +1, mismatched domain -1, other work email +1); posted by the company or its employee +2; careers/ATS link +1; specific role + company + details +1; personal email only with no company -2; WhatsApp/phone only with no company -2; engagement bait -2; shared by a job-sharing page -1; mass-hiring post -3; any payment/fee = dropped. **High ≥3, Medium 1–2, Low ≤0 → dropped.** Cards show the badge and reasons; Medium says to check the original post. The user chose NOT to use "same company has a listing in our data" as a signal.
- Also dropped: internships/freshers/backdoor/referral-farming/courses (`SPAM_RE`), "immediate joiners only" (`IMMEDIATE_RE`), reposts (same text or same role + company).
- **Akanksha's posts tab runs 18 queries x 4 posts = 72 posts/day** (about $4.30/month on its own token, under the $5 free credit). A tab can set `max_posts_per_query` to override the global setting. Keep queries x posts x 30 x $0.002 under about $4.
- **More post filters (5 Dec, second pass):** jobs in the UK/abroad (also when the post says remote), non-engineering roles (recruiter, sales, HR), multi-client round-ups, "hiring 50 developers" posts, and avoid words found in the post's headline (e.g. full-stack) are dropped.
- **Extra post filters (5 Dec):** round-ups of several companies, agency adverts, posts outside India and duplicates with the same email are dropped. Reshares by job-sharing accounts ("I am not a recruiter", WhatsApp channel, career alert) and "comment Interested / want the apply link" bait lower trust.
- **Resume links:** each tab's `cv_link` in `jobs/config.json` (posts tabs fall back to their base tab) is added automatically to every email draft, LinkedIn message and copied application message. Don't write "resume attached" in `message` fields.
- **Posts tabs use their own Apify token** via `posts_token_env` (Akanksha: secret `APIFY_TOKEN_AKANKSHA_POSTS`; Shreyash's will be `APIFY_TOKEN_SHREYASH_POSTS`). If that secret is missing, the run falls back to the tab's `apify_token_env` and notes it in the run log. Run the posts tab only on the posts token, never mix.
- **Shreyash's posts tabs added 5 Dec:** `shreyash-networking-posts` (token `APIFY_TOKEN_SHREYASH_NET_POSTS`, falls back to `APIFY_TOKEN_SHREYASH_POSTS`) and `shreyash-backend-posts` (`APIFY_TOKEN_SHREYASH_POSTS`), 18 queries x 4 posts each, about $4.30/month per token. `posts_token_env` can be a list; the first secret that is set is used. `--only` and `only:` accept a comma-separated list of tabs.
- **First posts tab: `akanksha-java-posts`** (base `akanksha-java`, her Apify token). The user chose one posts tab per existing tab, starting with hers; add Shreyash's (`shreyash-networking-posts`, `shreyash-backend-posts`) only after he has checked his Apify credit.
- Site: post cards show the post text, the author as recruiter, and the email box defaults to the recruiter version with the author's first name and the email from the post. `referral_pitch.py` maps posts tabs to their base tab for pitches.

## 5. Schedule (changed 3 Dec 2026)

GitHub's own schedule was starting runs 7–18+ hours late, so the main trigger is now a **daily Claude scheduled task** (about 12:32 PM IST):
1. It commits a timestamp to `.github/run-request`. The workflow has a `push` trigger on that path, so the search starts within a minute (pushes made with a personal token do trigger workflows).
2. It waits for the "Jobs for <date>" commit (usually 15–20 min), then does the AI review (section 6), runs `jobs/referral_pitch.py`, pushes `scored.json`, and sends the user the top picks.
- The GitHub `schedule` (about 3:17 PM IST) is only a backup.
- Guard: **automatic runs** (push, schedule) skip if a search ran in the last **18 hours**, so Apify is never charged twice a day. **Manual "Run workflow" always runs.**
- `api/run-jobs.js` (a Vercel Cron alternative) is in the repo but not switched on: it needs `GH_DISPATCH_TOKEN` and `CRON_SECRET` env vars in Vercel and a `crons` entry in `vercel.json`.
- Check runs on the public page github.com/shreyashtiwari06/job-shortlist/actions.

Use **Run workflow** (Actions → Daily jobs), never **Re-run** on an old run.

## 6. How to do the daily AI review ("check jobs")

1. Fetch `jobs.json` and `scored.json` (raw links above, or `git clone` the public repo).
2. Unreviewed jobs = jobs whose key `"<tab>:<id>"` is not in `scored.json` → `jobs`. Keys are per tab, because the same job can appear in two tabs with different scores.
3. Read `profiles.md`. For each unreviewed job decide:
   - `score` (out of 10, one decimal allowed), `verdict` = `Apply` (about 7+), `Maybe` (5–6.5), `Skip` (below 5)
   - `reason`: one plain sentence on why
   - `missing`: short list of gaps
   - For **Apply** only: `message` (recruiter/referral message) and `bullets` (3–4 resume points to bring forward)
4. **Quick mode** (preferred when there are many jobs): full detail for the best jobs, short verdicts for the rest.
5. Merge into `scored.json`, set `"date"` to the review date, and either push it with the user's token (GitHub contents API) or give the user the file to upload to `jobs/data/`.
   - **New account (from 30 Nov 2026):** the GitHub API (api.github.com) is blocked in this environment unless GitHub is connected in claude.ai, which it isn't. Clone the public repo, commit, and `git push` over HTTPS with the user's token instead (pass it as an `http.extraHeader` Basic auth header, never in a file). Starting or checking workflow runs needs the API, so the user does that from the Actions tab.
5b. Run `python3 jobs/referral_pitch.py` from the repo root. It adds a `pitch` (intro + the two profile achievements that best match the job) to every job (any source) rated Apply or Maybe that doesn't have one yet. The site's "Email someone at the company" box uses it for both the referral email (to an employee) and the recruiter/HR email. Spot-check a few pitches; edit the fact list in that script, not the pitches, if something reads wrong. Facts there must come from `profiles.md` only.
6. Reply with the best picks per tab (company, role, location, score) plus any useful pattern you noticed. No long lists.

`scored.json` format:

```json
{
  "date": "2026-11-26",
  "jobs": {
    "akanksha-java:093c402d4458": {
      "score": 8.5, "verdict": "Apply",
      "reason": "One plain sentence.",
      "missing": ["Kubernetes"],
      "message": "Short recruiter/referral message.",
      "bullets": ["Resume point", "Resume point"],
      "pitch": "Job-specific middle paragraph for the referral/recruiter email (added by jobs/referral_pitch.py)."
    }
  }
}
```

### Message templates used so far (fill in role and company)

- **Shreyash, networking:** "Hi, I'm Shreyash, a Python engineer with nearly 3 years at Benison Technologies building SD-WAN device software on OpenWrt. I delivered our end-to-end IPsec feature on strongSwan (Employee of the Quarter, Q1 2026) and built BGP/BFD over IPsec with FRR, with sub-second failover. I'd love to be considered for the {role} role at {company}. Could we have a quick chat, or could you refer me?"
- **Shreyash, backend:** "Hi, I'm Shreyash, a Python backend engineer with nearly 3 years at Benison Technologies. I built an event-driven asyncio service on Kafka with TLS/mTLS and automatic rollback, plus HA failover services and a runtime config-management service. I'm interested in the {role} role at {company} and would value a quick chat or a referral."
- **Akanksha:** "Hi, I'm Akanksha, a Java backend developer with 3 years on Spring Boot microservices. At Paymonk I built AEPS, BBPS and DMT payment APIs with JWT/RBAC and Redis, and at Harij Softech I build audit-workflow and Spring Batch services for a European client. I'd love to be considered for the {role} role at {company}. Could we connect, or could you refer me?"

Only use facts from `profiles.md`. Never exaggerate numbers or invent skills.

## 7. Review rules learned so far

- 3 years of experience: ranges starting at 2 or 3 are fine; **4+** is a stretch (Maybe at best); 5+ is Skip.
- Watch for wording without "years" (for example "6+ software engineering experience"). The filter now catches these, but double-check.
- Some roles cap experience (for example Visa "6–24 months only"): Skip, since they're over the limit.
- Skip lead, staff, principal, architect, VP/AVP (usually), manager roles.
- For the networking tab, **operations** roles (NOC, L1/L2 support, TAC, network administration, firewall ops) are Skip or low Maybe; software/automation roles are the target. C/C++ data-plane roles are a stretch.
- Skip QA/SDET, full stack/frontend-heavy, .NET, SAP, pure data/ETL roles, and other languages as the main stack (Go-first, Kotlin, Rails) unless clearly secondary.
- "Immediate joiners only" → Skip (notice period).
- Very low pay (for example up to 3–4.5 LPA) → Skip.
- When one company posts the same role at several levels (Zscaler, Deloitte, Kotak, PocketFM), mark the best-fit one Apply and the others Maybe with "apply to one".
- Akanksha's fintech/payments background (AEPS, BBPS, DMT) is a strong angle for payments, banking, lending and billing roles. Her Spring AI/RAG work helps for "Java + AI" roles.
- Shreyash's HA, failover, deadlock debugging and Linux work helps for systems, SRE/production engineering and distributed-systems roles.
- Big companies often post many near-identical listings (Infosys posted about 10 Java roles in one night, many for Hyderabad): mark one or two best-located ones Maybe/Apply and tell the user to apply to just one or two.
- Emails in postings can be company inboxes (for example Oracle's accommodations address), not recruiters. Say so in the reason. The site already hides accommodation, no-reply, support and privacy inboxes from the "Email recruiter" button.
- When a job names a recruiter, mention it in the reply so they use "Message recruiter on LinkedIn".
- **LinkedIn post rows** (tab ids ending `-posts`, source "LinkedIn post"): judge from the post text and the base tab's profile, and weigh the `trust` level and `trust_notes` (Medium = say "check the original post first"). Same experience/city/stack rules. The "title" is extracted and may be rough; say the real role in the reason. A post with an email or a named hiring manager is worth more (mention it). Skip posts that are really agency spam with no role, or generic "we're hiring across teams" with no matching role.

## 8. Open decisions and ideas

### Auto-apply (the users want it; decision pending, they're discussing)

Options presented on 27 Nov 2026, safest first. Ask which one they chose before building:

1. **One-tap Apply queue (recommended):** "Start applying" walks through Apply-rated jobs by score; each tap copies the message and opens the job, an autofill extension (Simplify or Lazee) fills the form, the user submits and taps "Done, next" (marks Applied, opens the next). About 30–60 seconds per job. No account risk.
2. **Automatic emails only where a posting lists an email:** send the message + resume from the user's Gmail each night, few per day. Hands-free but covers few jobs.
3. **Auto-apply bot on the user's own laptop** (needs their logged-in browser, can't run on GitHub): LinkedIn Easy Apply only, Apply-rated jobs only, max 5–10 a day with human-like pauses, skip any job asking a question it can't answer truthfully from saved answers (notice period, CTC, skill years), log everything. Honest risks: LinkedIn may restrict the account; breaks when pages change. Don't automate Naukri (CAPTCHAs, stricter).

Questions they were weighing: how many applications a day they actually want, how much they rely on their LinkedIn profile, how many Apply jobs are LinkedIn Easy Apply, who keeps a laptop running, and whether both pick the same option. If they choose option 3, build it with exactly the limits above and keep the advice honest but respect their choice.

### Referrals (suggested, not built)

A **"Find referrals"** button per Apply job that opens normal LinkedIn searches the user clicks themselves (no scraping, no cost): RKGIT (Raj Kumar Goel Institute of Technology) alumni at that company (both are RKGIT grads), engineers in their role there, and talent-acquisition people there, plus a copied referral request like: "Hi {name}, I saw you're at {company} and also from RKGIT. I'm applying for the {role} role there and have 3 years of {stack} experience. Would you be open to referring me? Happy to share my resume." Other free routes discussed: LinkedIn hiring posts that include emails, their own network, r/developersIndia referral threads and tech groups.

### Other ideas not built

- **Claude API auto-review** in the GitHub workflow (Claude Haiku, about $1–2/month), API key as a GitHub secret.
- Raise the per-tab cap from 25 to 35 (every run hits 25); tighten Hirist so jobs starting at 4+ years are dropped.
- Real Gmail drafts with the CV attached (Gmail API sign-in per person); Hirist recruiter names into outreach.
- A permanent "already shown" list, tailored resume PDFs per job, LinkedIn hiring posts as a source.

**Decided against / turned off:** email-finder services (Hunter needs a work email, which they shouldn't use for a job search; the Apify Work Email Finder was built but switched off at their request), free proxies.

## 9. Access and security

- The old GitHub token belongs to the old chats. **Create a new fine-grained token** for the new account's chats: only the `job-shortlist` repo, **Contents: Read and write** and **Workflows: Read and write** (add **Actions: Read and write** if Claude should start runs). Expiry 30 days. Delete the old token.
- The two Apify tokens were once pasted in a chat; if they haven't been replaced yet, create new ones in Apify (Settings → API & Integrations) and update the GitHub secrets.
- Never put tokens in files in this public repo.

## 10. Starting in the new account

1. Create a **Project** called "Job shortlist" and add this file as project knowledge.
2. Open a new chat in that project and paste: *"Read CLAUDE_HANDOVER.md. This is my job-shortlist tool. Continue helping me the same way. Here is my GitHub token: …"*
3. For the daily review, just say **"check jobs"**.
