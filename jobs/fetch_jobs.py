"""Daily job fetcher for the Jobs page.

Collects fresh jobs from LinkedIn and Indeed (JobSpy, free) and Naukri, Instahyre and Hirist (Apify),
filters them per tab, gives each a keyword score and keeps a rolling 7-day list
in jobs/data/jobs.json. AI scoring is added separately in jobs/data/scored.json.

Run locally:  python jobs/fetch_jobs.py
Dry run with sample data (no network):  python jobs/fetch_jobs.py --sample
"""

import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
DATA_DIR = ROOT / "data"
JOBS_FILE = DATA_DIR / "jobs.json"
SETTINGS = CONFIG["settings"]

NOW = datetime.now(timezone.utc)
TODAY = NOW.astimezone(timezone(timedelta(hours=5, minutes=30))).date().isoformat()


def log(msg):
    print(f"[jobs] {msg}", flush=True)


# ---------------------------------------------------------------- helpers

def clean(value):
    """Turn pandas NaN/None and odd types into plain strings."""
    if value is None:
        return ""
    if isinstance(value, float) and value != value:  # NaN
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value if v)
    return str(value).strip()


def job_id(url, title, company):
    base = url.strip().lower() if url else f"{title}|{company}".lower()
    return hashlib.sha1(base.encode()).hexdigest()[:12]


def fingerprint(title, company):
    """Same job posted on two boards should appear once."""
    t = re.sub(r"[^a-z0-9]", "", title.lower())
    c = re.sub(r"[^a-z0-9]", "", company.lower())
    return f"{t}|{c}"


EXP_RANGE = re.compile(r"(\d{1,2})\s*(?:\+)?\s*(?:-|to|–)\s*(\d{1,2})\s*\+?\s*(?:years|yrs|year)", re.I)
EXP_MIN = re.compile(r"(?:minimum|min\.?|at least|atleast)?\s*(\d{1,2})\s*\+?\s*(?:years|yrs)", re.I)
# "6+ software engineering experience", "minimum 5 experience", "7+ of experience" (no "years" word)
EXP_NOUNIT = re.compile(r"(?<![\d.])(\d{1,2})\s*\+\s*(?:of\s+)?(?:[a-z/&-]+\s+){0,4}experience"
                        r"|(?:minimum|min\.?|at least|atleast)\s+(\d{1,2})\s+(?:[a-z/&-]+\s+){0,4}experience", re.I)


def parse_experience(text):
    """Return (min, max) years mentioned in text, or (None, None)."""
    m = EXP_RANGE.search(text)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        if lo <= hi <= 30:
            return lo, hi
    m = EXP_MIN.search(text)
    if m:
        lo = int(m.group(1))
        if lo <= 30:
            return lo, None
    m = EXP_NOUNIT.search(text)
    if m:
        lo = int(m.group(1) or m.group(2))
        if 1 <= lo <= 20:
            return lo, None
    return None, None


def contains(text, word):
    word = word.lower()
    if word.endswith(" ") or not word[-1].isalnum():
        return word in text
    return re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", text) is not None


def work_mode(job):
    """Remote, Hybrid, Office, or '' when the posting does not say."""
    head = " ".join([job["title"], job["location"], job["description"][:2500]]).lower()
    if job.get("is_remote") or re.search(r"\b(fully remote|remote|work from home|wfh)\b", job["location"].lower() + " " + job["title"].lower()):
        return "Remote"
    if "hybrid" in head:
        return "Hybrid"
    if re.search(r"\b(work from home|wfh|remote-first|fully remote)\b", head):
        return "Remote"
    if re.search(r"\b(work from office|wfo|on-site|onsite|in-office)\b", head):
        return "Office"
    return ""


# ---------------------------------------------------------------- sources

def fetch_jobspy(tab):
    """LinkedIn + Indeed via JobSpy. Free, but boards can rate-limit."""
    from jobspy import scrape_jobs

    rows, errors = [], []
    places = [f"{c}, India" for c in tab["cities"]]
    def blocked(df):
        errs = df.attrs.get("errors") or {}
        return any("429" in str(v) for k, v in errs.items() if "linkedin" in str(k).lower())

    for place in places:
        try:
            df = scrape_jobs(
                site_name=SETTINGS["jobspy_sites"],
                search_term=tab["query"],
                location=place,
                results_wanted=SETTINGS["jobspy_results_per_city"],
                hours_old=SETTINGS["hours_old"],
                country_indeed="India",
                fetch_description=True,
                verbose=0,
            )
            if blocked(df):
                # LinkedIn's rate limit clears in about a minute: wait, then retry LinkedIn once.
                log(f"  linkedin blocked for {place}; retrying in 65 s")
                time.sleep(65)
                try:
                    retry = scrape_jobs(
                        site_name=["linkedin"], search_term=tab["query"], location=place,
                        results_wanted=SETTINGS["jobspy_results_per_city"],
                        hours_old=SETTINGS["hours_old"], fetch_description=True, verbose=0,
                    )
                    if not blocked(retry):
                        errs = dict(df.attrs.get("errors") or {})
                        errs = {k: v for k, v in errs.items() if "linkedin" not in str(k).lower()}
                        import pandas as pd
                        df = pd.concat([df, retry], ignore_index=True)
                        df.attrs["errors"] = errs
                        log(f"  linkedin retry for {place} worked")
                except Exception as exc:
                    errors.append(f"linkedin retry ({place}): {exc}")
            for err_site, err in (df.attrs.get("errors") or {}).items():
                errors.append(f"{err_site} ({place}): {err}")
            for rec in df.to_dict("records"):
                rows.append({
                    "source": clean(rec.get("site")).title() or "JobSpy",
                    "title": clean(rec.get("title")),
                    "company": clean(rec.get("company")),
                    "location": clean(rec.get("location")) or place,
                    "url": clean(rec.get("job_url")),
                    "apply_url": clean(rec.get("job_url_direct")) or clean(rec.get("job_url")),
                    "posted": clean(rec.get("date_posted")),
                    "description": clean(rec.get("description")),
                    "is_remote": rec.get("is_remote") is True,
                    "experience_text": clean(rec.get("experience_range")),
                    "salary": "",
                    "skills": clean(rec.get("skills")),
                    "emails": clean(rec.get("emails")),
                })
        except Exception as exc:  # one failed city should not stop the run
            errors.append(f"jobspy ({place}): {exc}")
        time.sleep(4)  # be gentle; LinkedIn returns 429 on bursts

    if tab.get("include_remote"):
        try:
            df = scrape_jobs(
                site_name=["linkedin"], search_term=tab["query"], location="India",
                is_remote=True, results_wanted=SETTINGS["jobspy_results_per_city"],
                hours_old=SETTINGS["hours_old"], fetch_description=True, verbose=0,
            )
            for rec in df.to_dict("records"):
                rows.append({
                    "source": "Linkedin", "title": clean(rec.get("title")),
                    "company": clean(rec.get("company")), "location": "Remote",
                    "url": clean(rec.get("job_url")),
                    "apply_url": clean(rec.get("job_url_direct")) or clean(rec.get("job_url")),
                    "posted": clean(rec.get("date_posted")),
                    "description": clean(rec.get("description")), "is_remote": True,
                    "experience_text": "", "salary": "", "skills": "",
                    "emails": clean(rec.get("emails")),
                })
        except Exception as exc:
            errors.append(f"jobspy (remote): {exc}")
    return rows, errors


def fetch_naukri(tab):
    """Naukri via one Apify run per tab (all terms x all cities in one run)."""
    token = os.environ.get(tab["apify_token_env"], "").strip()
    if not token:
        return [], [f"naukri: {tab['apify_token_env']} is not set, skipped"]

    from apify_client import ApifyClient

    locations = list(tab["cities"]) + (["Remote"] if tab.get("include_remote") else [])
    run_input = {
        "searchTerm": "\n".join(tab["naukri_terms"]),
        "location": "\n".join(locations),
        "postedWithinDays": SETTINGS["naukri_posted_within_days"],
        "experienceYears": tab["experience"]["naukri_years"],
        "sortBy": "date",
        "maxItems": SETTINGS["naukri_max_items_per_tab"],
    }
    try:
        client = ApifyClient(token)
        run = client.actor(SETTINGS["naukri_actor"]).call(
            run_input=run_input,
            max_items=SETTINGS["naukri_max_items_per_tab"],
            max_total_charge_usd=Decimal(str(SETTINGS["naukri_max_charge_usd_per_run"])),
        )
        if run is None:
            return [], ["naukri: run did not finish"]
        ds_id = run.get("defaultDatasetId") if isinstance(run, dict) else getattr(run, "default_dataset_id", None)
        items = list(client.dataset(ds_id).iterate_items())
    except Exception as exc:
        return [], [f"naukri: {exc}"]

    rows = []
    for it in items:
        lo, hi = it.get("experienceMinYears"), it.get("experienceMaxYears")
        rows.append({
            "source": "Naukri",
            "title": clean(it.get("title")),
            "company": clean(it.get("companyName")),
            "location": clean(it.get("location")),
            "url": clean(it.get("jobUrl")),
            "apply_url": clean(it.get("jobUrl")),
            "posted": clean(it.get("postedAt")) or clean(it.get("postedAtRaw")),
            "description": clean(it.get("descriptionText")),
            "is_remote": "remote" in clean(it.get("location")).lower(),
            "experience_text": clean(it.get("experienceRaw")),
            "exp_min": lo if isinstance(lo, (int, float)) else None,
            "exp_max": hi if isinstance(hi, (int, float)) else None,
            "salary": clean(it.get("salaryRaw")),
            "skills": clean(it.get("skills")),
            "emails": "",
        })
    return rows, []


# Instahyre and Hirist (Apify). Both actors keep their own memory of jobs they
# already returned (monitor mode), so each day you only pay for new listings.

PLACES_EXTRA = {"Gurugram": "Gurgaon", "Bengaluru": "Bangalore", "Delhi": "Delhi NCR"}


def _run_extra(client, source, run_input, max_items):
    cfg = SETTINGS["extra_sources"][source]
    cap = Decimal(str(round(max_items * cfg["price_per_job_usd"] * 1.5 + 0.01, 3)))
    run = client.actor(cfg["actor"]).call(run_input=run_input, max_items=max_items, max_total_charge_usd=cap)
    if run is None:
        raise RuntimeError("run did not finish")
    ds_id = run.get("defaultDatasetId") if isinstance(run, dict) else getattr(run, "default_dataset_id", None)
    return list(client.dataset(ds_id).iterate_items())


def fetch_extra(tab):
    """Instahyre and Hirist for one tab. Returns (rows, errors)."""
    extra = tab.get("extra") or {}
    if not extra:
        return [], []
    token = os.environ.get(tab["apify_token_env"], "").strip()
    if not token:
        return [], [f"instahyre/hirist: {tab['apify_token_env']} is not set, skipped"]

    from apify_client import ApifyClient

    client = ApifyClient(token)
    cities = [PLACES_EXTRA.get(c, c) for c in tab["cities"]]
    years = tab["experience"]["naukri_years"]
    rows, errors = [], []

    ih = extra.get("instahyre")
    if ih and ih.get("max_items"):
        run_input = {
            "skills": ih["skills"],
            "locations": cities + (["Work From Home"] if tab.get("include_remote") else []),
            "years": years, "companySize": "any", "jobType": "full-time",
            "maxItems": ih["max_items"], "monitorMode": True,
        }
        if ih.get("job_functions"):
            run_input["jobFunctions"] = ih["job_functions"]
        try:
            items = _run_extra(client, "instahyre", run_input, ih["max_items"])
            for it in items:
                if clean(it.get("changeType")).lower() == "removed":
                    continue
                locs = it.get("locations") or []
                rows.append({
                    "source": "Instahyre", "title": clean(it.get("title")),
                    "company": clean(it.get("employerName")), "location": clean(locs),
                    "url": clean(it.get("jobUrl")), "apply_url": clean(it.get("jobUrl")),
                    "posted": clean(it.get("scrapedAt")), "description": "",
                    "is_remote": any("home" in clean(l).lower() or "remote" in clean(l).lower() for l in locs),
                    "experience_text": "", "salary": "", "skills": clean(it.get("keywords")), "emails": "",
                })
            log(f"  instahyre: {len(items)}")
        except Exception as exc:
            errors.append(f"instahyre: {exc}")

    hi = extra.get("hirist")
    if hi and hi.get("max_items"):
        run_input = {
            "site": "hirist", "queries": hi["queries"],
            "locations": cities + (["Remote"] if tab.get("include_remote") else []),
            "minExperience": years, "maxExperience": tab["experience"]["max"],
            "maxItems": hi["max_items"], "includeDescription": True, "onlyNew": True,
        }
        try:
            items = _run_extra(client, "hirist", run_input, hi["max_items"])
            for it in items:
                lo, hm = it.get("experienceMin"), it.get("experienceMax")
                smin, smax = it.get("salaryMin"), it.get("salaryMax")
                salary = ""
                if isinstance(smin, (int, float)) and isinstance(smax, (int, float)):
                    salary = f"{smin/100000:g}-{smax/100000:g} LPA"
                rows.append({
                    "source": "Hirist", "title": clean(it.get("title")),
                    "company": clean(it.get("company")) or "Confidential",
                    "location": clean(it.get("locations")),
                    "url": clean(it.get("jobUrl")),
                    "apply_url": clean(it.get("applyUrl")) or clean(it.get("jobUrl")),
                    "posted": clean(it.get("postedAt")),
                    "description": clean(it.get("description")) or clean(it.get("descriptionSnippet")),
                    "is_remote": it.get("remote") is True,
                    "experience_text": f"{lo}-{hm} Yrs" if lo is not None and hm is not None else "",
                    "exp_min": lo if isinstance(lo, (int, float)) else None,
                    "exp_max": hm if isinstance(hm, (int, float)) else None,
                    "salary": salary, "skills": clean(it.get("skills")), "emails": "",
                })
            log(f"  hirist: {len(items)}")
        except Exception as exc:
            errors.append(f"hirist: {exc}")
    return rows, errors


# LinkedIn jobs that name a recruiter (Apify, public pages, no login). Only about
# 1 in 5 LinkedIn postings shows a recruiter, so this is a small, cheap extra run.

LI_PLACES = {
    "Noida": "Noida, Uttar Pradesh, India", "Gurugram": "Gurugram, Haryana, India",
    "Delhi": "Delhi, India", "Bengaluru": "Bengaluru, Karnataka, India", "Pune": "Pune, Maharashtra, India",
}


def fetch_linkedin_recruiters(tab):
    cfg = SETTINGS.get("linkedin_recruiters") or {}
    if not cfg.get("enabled"):
        return [], []
    token = os.environ.get(tab["apify_token_env"], "").strip()
    if not token:
        return [], []
    from apify_client import ApifyClient

    client = ApifyClient(token)
    n = cfg.get("max_per_tab", 15)
    run_input = {
        "searchKeywords": tab["naukri_terms"],
        "locations": [LI_PLACES.get(c, f"{c}, India") for c in tab["cities"]],
        "maxResults": n, "postedWithin": "past24Hours", "sortBy": "recent",
        "excludeJobTitleKeywords": [w.strip() for w in tab["avoid_in_title"]],
        "includeRecruiterDetails": True, "extractPublicEmails": True,
        "includeCompanyDetails": False, "removeDuplicates": True,
        "skipKnownJobsForDays": 30, "historyName": f"job-shortlist-{tab['id']}",
    }
    try:
        cap = Decimal(str(round(n * cfg.get("price_per_job_usd", 0.001) * 2 + 0.01, 3)))
        run = client.actor(cfg["actor"]).call(run_input=run_input, max_items=n, max_total_charge_usd=cap)
        if run is None:
            return [], ["linkedin recruiters: run did not finish"]
        ds_id = run.get("defaultDatasetId") if isinstance(run, dict) else getattr(run, "default_dataset_id", None)
        items = list(client.dataset(ds_id).iterate_items())
    except Exception as exc:
        return [], [f"linkedin recruiters: {exc}"]

    rows = []
    for it in items:
        rec = it.get("recruiter") or {}
        sal = it.get("salary") or {}
        rows.append({
            "source": "LinkedIn", "title": clean(it.get("title")), "company": clean(it.get("companyName")),
            "location": clean(it.get("location")), "url": clean(it.get("jobUrl")),
            "apply_url": clean(it.get("applyUrl")) or clean(it.get("jobUrl")),
            "posted": clean(it.get("postedAt")), "description": clean(it.get("descriptionText")),
            "is_remote": clean(it.get("workplaceType")).lower() == "remote",
            "experience_text": clean(it.get("seniorityLevel")), "salary": clean(sal.get("text")),
            "skills": "", "emails": clean(it.get("emails")),
            "recruiter_name": clean(rec.get("name")), "recruiter_title": clean(rec.get("title")),
            "recruiter_url": clean(rec.get("linkedinUrl")),
        })
    log(f"  linkedin (recruiter details): {len(items)}, with a recruiter: {sum(1 for r in rows if r['recruiter_name'])}")
    return rows, []


def apify_find_emails(token, people):
    """Work Email Finder on Apify (uses Hunter's index; no Hunter account needed).
    people: list of dicts with externalId plus linkedinUrl or fullName+company.
    Returns {externalId: (email, label)} for addresses worth using."""
    from apify_client import ApifyClient

    cfg = SETTINGS["hunter"]
    client = ApifyClient(token)
    run = client.actor(cfg.get("apify_actor", "coregent/work-email-finder")).call(
        run_input={"peopleRecords": people, "maxTotalResults": len(people), "verifyEmails": False,
                   "emailTypes": ["personal"], "includeSummary": False},
        max_total_charge_usd=Decimal(str(cfg.get("max_charge_usd_per_run", 0.2))),
    )
    if run is None:
        raise RuntimeError("email finder run did not finish")
    ds_id = run.get("defaultDatasetId") if isinstance(run, dict) else getattr(run, "default_dataset_id", None)
    found = {}
    for row in client.dataset(ds_id).iterate_items():
        email = row.get("email")
        if not row.get("emailFound") or not email:
            continue
        verified = row.get("isVerified") is True
        seen = row.get("emailSourceType") == "found" and (row.get("sourceCount") or 0) > 0
        conf = row.get("confidenceScore") or 0
        if verified:
            found[row.get("externalId")] = (email, "verified")
        elif seen and conf >= cfg.get("min_confidence", 80):
            found[row.get("externalId")] = (email, f"{conf}% sure")
    return found


def find_recruiter_emails(jobs, usage):
    """Spend a small monthly budget finding work emails for the best jobs that name a recruiter."""
    cfg = SETTINGS.get("hunter") or {}
    if not cfg.get("enabled"):
        return []
    month = TODAY[:7]
    tabs = {t["id"]: t for t in CONFIG["tabs"]}
    batches, per_run, notes = {}, {}, []
    for job in sorted(jobs, key=lambda j: -j["keyword_score"]):
        t = tabs[job["tab"]]
        person = t["person"].lower()
        if not job.get("recruiter_name") or job.get("recruiter_email"):
            continue
        if job["keyword_score"] < cfg.get("min_keyword_score", 65):
            continue
        used = usage.setdefault(month, {}).get(person, 0)
        if used + per_run.get(person, 0) >= cfg.get("monthly_budget_per_person", 20):
            continue
        if per_run.get(person, 0) >= cfg.get("max_per_run_per_person", 2):
            continue
        per_run[person] = per_run.get(person, 0) + 1
        rec = {"externalId": f"{job['tab']}:{job['id']}"}
        if job.get("recruiter_url"):
            rec["linkedinUrl"] = job["recruiter_url"]
        else:
            rec.update({"fullName": job["recruiter_name"], "company": job["company"]})
        batches.setdefault(t["apify_token_env"], []).append((person, rec, job))

    for token_env, items in batches.items():
        token = os.environ.get(token_env, "").strip()
        if not token:
            continue
        for person, _, _ in items:
            usage[month][person] = usage[month].get(person, 0) + 1
        try:
            found = apify_find_emails(token, [rec for _, rec, _ in items])
        except Exception as exc:
            notes.append(f"email finder: {exc}")
            continue
        for _, rec, job in items:
            hit = found.get(rec["externalId"])
            if hit:
                job["recruiter_email"], job["recruiter_email_score"] = hit
                log(f"  email found for {job['recruiter_name']} at {job['company']} ({hit[1]})")
    return notes


# ---------------------------------------------------------------- scoring

def score_job(job, tab):
    """Return (score 0-100, matched keywords, drop_reason or None)."""
    title = job["title"].lower()
    text = " ".join([job["title"], job["description"], job["skills"], job["experience_text"]]).lower()

    if not job["title"] or not job["url"]:
        return 0, [], "missing title or link"
    if not any(contains(title, w) for w in tab["title_must_have_any"]):
        return 0, [], "title off-target"
    for w in tab["avoid_in_title"]:
        if contains(title, w):
            return 0, [], f"title has '{w.strip()}'"

    lo, hi = job.get("exp_min"), job.get("exp_max")
    if lo is None and hi is None:
        lo, hi = parse_experience(job["experience_text"] + " " + job["description"][:1500])
    exp = tab["experience"]
    if lo is not None and lo > exp["max"]:
        return 0, [], f"needs {lo}+ years"
    if hi is not None and hi < exp["min"]:
        return 0, [], f"for {hi} years or less"

    raw, matched = 0, []
    for word, weight in tab["keywords"].items():
        if contains(text, word.strip()):
            raw += weight
            matched.append(word.strip())
    for word, penalty in tab["avoid_in_text"].items():
        if contains(text, word):
            raw += penalty

    if not job["description"]:
        raw = int(raw * 1.4)  # title-only rows have less text to match on

    raw += SETTINGS.get("work_mode_bonus", {}).get(job.get("work_mode", ""), 0)

    best = sum(sorted(tab["keywords"].values(), reverse=True)[:6])
    score = max(0, min(100, round(25 + 75 * raw / best)))
    return score, matched, None


# ---------------------------------------------------------------- LinkedIn hiring posts
# Tabs with "kind": "posts" collect public LinkedIn posts ("We're hiring ... send your CV")
# through an Apify post-search actor (no LinkedIn login), then filter them here.

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
HIRING_RE = re.compile(r"\b(hiring|we'?re hiring|we are hiring|job opening|openings?|vacanc(?:y|ies)|"
                       r"looking for (?:an? )?(?:experienced |skilled |talented )?[\w+#./-]+ (?:developers?|engineers?)|"
                       r"(?:send|share|drop|mail) (?:your |me your |us your )?(?:cv|resume|profile)|apply now|immediate requirement)\b", re.I)
SEEKER_RE = re.compile(r"(open ?to ?work|#opentowork|i(?: am|'m) (?:actively )?(?:looking|seeking) for (?:a )?(?:new )?(?:job|role|opportunit)|"
                       r"(?:looking|seeking) for (?:a )?(?:new )?(?:job|role|opportunit)|serving (?:my )?notice|"
                       r"laid off|please help me find)", re.I)
ROLE_RE = re.compile(r"(?:hiring|looking for|opening for|openings? for|requirement for|position)[\s:!|–-]*(?:an?\s+|for\s+)?"
                     r"(?:experienced\s+|senior\s+|sr\.?\s+)?((?:[A-Za-z][A-Za-z0-9+#./-]*\s+){0,4}?"
                     r"(?:developer|engineer|sde(?:[- ]?\d)?|programmer)s?)\b", re.I)
SPAM_RE = re.compile(r"\b(internships?|interns|unpaid|freshers?|backdoor|batch(?: of)? 20\d\d|20\d\d batch|get referred|for referral|"
                     r"referral (?:link|form)|courses?|bootcamp|training program|placement assistance|registration fee)\b", re.I)
IMMEDIATE_RE = re.compile(r"immediate joiners? only|only immediate joiners?|immediate joiners?\s*\(mandatory\)|joining:?\s*immediate", re.I)
COMPANY_TEXT_RE = [
    re.compile(r"(?i:company|organi[sz]ation|client)\s*[:\-\u2013]\s*\**([A-Z][\w&.'-]*(?:[ \t]+[A-Z][\w&.'-]*){0,3})"),
    re.compile(r"\b([A-Z][\w&.'-]+(?:[ \t]+[A-Z][\w&.'-]+){0,2})\s+is\s+(?i:urgently\s+|actively\s+)?(?i:hiring|looking\s+for)"),
    re.compile(r"(?i:developers?|engineers?)\s+at\s+([A-Z][\w&.'-]+(?:[ \t]+[A-Z][\w&.'-]+){0,2})"),
]
OTHER_CITIES = ["hyderabad", "chennai", "mumbai", "pune", "kolkata", "ahmedabad", "kochi", "jaipur", "chandigarh",
                "indore", "coimbatore", "trivandrum", "thiruvananthapuram", "mysore", "nagpur", "bhubaneswar", "lucknow"]
CITY_ALIASES = {"gurugram": ["gurgaon"], "bengaluru": ["bangalore"], "delhi": ["delhi ncr", "ncr", "new delhi"], "noida": ["greater noida"]}


# Trust check for posts: is this a genuine, specific opening worth an email?
FREE_MAIL = {"gmail.com", "yahoo.com", "yahoo.in", "outlook.com", "hotmail.com", "rediffmail.com", "ymail.com",
             "live.com", "icloud.com", "proton.me", "protonmail.com", "aol.com", "zohomail.in"}
PAYMENT_RE = re.compile(r"\b(registration (?:fee|charges?|amount)|security (?:deposit|amount)|refundable (?:fee|deposit)|"
                        r"pay(?:ment)? (?:of|for) (?:training|registration|joining)|processing fee|joining fee|paid training|"
                        r"charges? (?:apply|applicable))\b", re.I)
BAIT_RE = re.compile(r"(comment\s*[\"'“]?\s*interested|like\s*(?:,|and|&)\s*(?:share|repost)|follow (?:me|us|our page) for (?:more )?(?:job|update|opening)|"
                     r"tag (?:someone|your friends)|repost (?:for|to) (?:reach|help)|(?:drop|write|type|put)\s+(?:an?\s+)?[\"'\u201c]?\s*interested|"
                     r"want the apply link|(?:send|dm) (?:you )?the (?:application |apply )?link|follow \w+.{0,60}?(?:comment|link))", re.I)
RESHARE_RE = re.compile(r"(i am not a recruiter|i'?m not a recruiter|i share job|join (?:my|our) whats\s?app (?:jobs? )?channel|"
                        r"whats\s?app (?:jobs? )?channel|#jobnewspost|career alert)", re.I)
ROUNDUP_RE = re.compile(r"(here are \d+ |opportunity id|talent radar|job round-?up|\bpart \d of \d\b|"
                        r"\d+ (?:\w+ ){0,2}(?:opportunities|openings|roles|jobs) at (?:startups|top|various|leading)|"
                        r"multiple clients|on behalf of (?:our )?(?:multiple|various) clients|this week'?s (?:exciting )?opportunities)", re.I)
PROMO_RE = re.compile(r"(recruitment strategy|looking to strengthen your (?:\w+ )?team|we help (?:businesses|companies|employers)|"
                      r"hire with us|staffing solutions for|what does this mean for employers)", re.I)
FOREIGN_RE = re.compile(r"\b(europe|germany|belgium|united kingdom|london|hungary|budapest|netherlands|france|poland|warsaw|"
                        r"usa|united states|canada|dubai|uae|singapore|australia|uk|u\.k\.|england|scotland|ir35|hertfordshire|stevenage|"
                        r"manchester|birmingham|ireland|dublin|pakistan|karachi|lahore|islamabad|bangladesh|dhaka|nepal|sri lanka|"
                        r"georgia|texas|california|new york|florida|philippines|manila|nigeria|kenya)\b|\u00a3\s?\d", re.I)
NONTECH_RE = re.compile(r"hiring\W+(?:[\w-]+\W+){0,3}?(?:recruiters?|talent acquisition|hr (?:executive|associate|generalist)|"
                        r"sales|bdm|business development|marketing|telecallers?)\b", re.I)
AGGREGATOR_RE = re.compile(r"(helping job ?seekers|job (?:updates|alerts|openings daily)|jobs? for you|hiring updates|daily jobs|"
                           r"career (?:coach|guidance)|placement|job ?seekers|\bfollowers\b|job posts?|career alert|recruitment updates|"
                           r"job ?news|across multiple industries)", re.I)
MEGA_RE = re.compile(r"(mega(?: \w+)? (?:hiring|drive)|bulk hiring|multiple (?:roles|positions|openings)|various (?:roles|positions)|"
                     r"across (?:all )?(?:teams|domains|technologies)|walk-?in drive|hiring for (?:all|multiple) |"
                     r"(?:looking for|hiring:?) \d{2,} )", re.I)
ATS_RE = re.compile(r"(https?://\S*(?:careers|/jobs?/|greenhouse\.io|lever\.co|workday|myworkdayjobs|smartrecruiters|"
                    r"zohorecruit|naukri\.com/job|linkedin\.com/jobs)\S*)", re.I)
PHONE_RE = re.compile(r"(?:\+91[\s-]?)?\b[6-9]\d{9}\b|whats\s?app|wa\.me/", re.I)
CO_STOP = {"inc", "ltd", "limited", "pvt", "private", "technologies", "technology", "solutions", "india", "corp", "corporation",
           "llc", "services", "software", "systems", "group", "global", "the", "and", "labs", "tech", "consulting", "co"}


def _co_tokens(company):
    words = [w for w in re.findall(r"[a-z0-9]+", (company or "").lower()) if w not in CO_STOP and len(w) >= 3]
    return words


def post_trust(job):
    """Return (level, notes, drop_reason). level is High, Medium or Low."""
    text = job["description"]
    if PAYMENT_RE.search(text):
        return "Low", ["asks for a payment"], "asks for a payment"
    co = job.get("company", "") if job.get("company_known", True) else ""
    toks = _co_tokens(co)
    headline = (job.get("recruiter_title") or "").lower()
    poster = (job.get("recruiter_name") or "").lower()
    emails = [e.lower() for e in (job.get("emails") or "").split(", ") if e]
    work = [e for e in emails if e.split("@")[-1] not in FREE_MAIL]
    pts, notes = 0, []

    def dom_match(e):
        label = e.split("@")[-1].split(".")[0]
        return any(t in label or label in t for t in toks) or (len(label) >= 4 and label in re.sub(r"\W", "", co.lower()))

    if work and toks and any(dom_match(e) for e in work):
        pts += 3; notes.append("work email matches the company")
    elif work and toks:
        agency = [t for t in re.findall(r"[a-z0-9]+", headline) if len(t) >= 4 and t not in CO_STOP]
        if any(any(t in e.split("@")[-1] for t in agency) for e in work):
            pts += 1; notes.append("recruiter's own agency email")
        else:
            pts -= 1; notes.append("email domain doesn't match the company")
    elif work:
        pts += 1; notes.append("work email given")
    if toks and (any(t in headline for t in toks) or any(t in poster for t in toks)):
        pts += 2; notes.append("posted by the company or someone who works there")
    if ATS_RE.search(text):
        pts += 1; notes.append("links to a careers page or job listing")
    specific = job["title"] != "Hiring post" and bool(co) and (bool(job.get("experience_text")) or bool(job.get("location")))
    if specific:
        pts += 1; notes.append("names a specific role, company and details")
    if emails and not work and not toks:
        pts -= 2; notes.append("only a personal email, no company named")
    if not emails and PHONE_RE.search(text) and not toks:
        pts -= 2; notes.append("WhatsApp/phone only, no company named")
    if BAIT_RE.search(text):
        pts -= 2; notes.append("engagement bait (comment/like/follow)")
    if RESHARE_RE.search(text):
        pts -= 2; notes.append("reshared by a job-sharing account")
    if AGGREGATOR_RE.search(headline) or AGGREGATOR_RE.search(poster):
        pts -= 1; notes.append("shared by a job-sharing page, not the company")
    if MEGA_RE.search(text):
        pts -= 3; notes.append("generic mass-hiring post")
    level = "High" if pts >= 3 else "Medium" if pts >= 1 else "Low"
    return level, notes, ("low trust: " + (", ".join(n for n in notes if n) or "nothing specific")) if level == "Low" else None


def fetch_linkedin_posts(tab):
    cfg = SETTINGS.get("linkedin_posts") or {}
    if not cfg.get("enabled"):
        return [], ["linkedin posts: switched off in settings"]
    wanted = tab.get("posts_token_env") or tab["apify_token_env"]
    envs = (wanted if isinstance(wanted, list) else [wanted]) + [tab["apify_token_env"]]
    env = next((e for e in envs if os.environ.get(e, "").strip()), "")
    token = os.environ.get(env, "").strip() if env else ""
    note = [f"linkedin posts: {envs[0]} is not set, used {env} instead"] if token and env != envs[0] else []
    if not token:
        return [], [f"linkedin posts: {envs[0]} is not set, skipped"]
    from apify_client import ApifyClient

    per_q = int(tab.get("max_posts_per_query", cfg.get("max_posts_per_query", 5)))
    queries = tab["post_queries"]
    n = per_q * len(queries)
    run_input = {"searchQueries": queries, "maxPosts": per_q, "postedLimit": cfg.get("posted_limit", "24h"),
                 "sortBy": "date", "profileScraperMode": "short", "scrapeReactions": False, "scrapeComments": False}
    try:
        client = ApifyClient(token)
        cap = Decimal(str(round(n * cfg.get("price_per_post_usd", 0.002) * 1.5 + 0.01, 3)))
        run = client.actor(cfg["actor"]).call(run_input=run_input, max_items=n, max_total_charge_usd=cap)
        if run is None:
            return [], ["linkedin posts: run did not finish"]
        ds_id = run.get("defaultDatasetId") if isinstance(run, dict) else getattr(run, "default_dataset_id", None)
        items = list(client.dataset(ds_id).iterate_items())
    except Exception as exc:
        return [], [f"linkedin posts: {exc}"]

    rows = [r for r in (post_to_row(it) for it in items) if r]
    log(f"  linkedin posts: {len(items)} fetched, {len(rows)} usable")
    return rows, []


def post_to_row(it):
    if not isinstance(it, dict) or (it.get("type") not in (None, "post")):
        return None
    text = clean(it.get("content"))
    url = clean(it.get("linkedinUrl")) or clean((it.get("socialContent") or {}).get("shareUrl"))
    if not text or not url:
        return None
    a = it.get("author") or {}
    name, info = clean(a.get("name")), clean(a.get("info"))
    m = ROLE_RE.search(text)
    role = re.sub(r"\s+", " ", m.group(1)).strip() if m else ""
    role = role[:1].upper() + role[1:] if role else "Hiring post"
    co = ""
    for rx in COMPANY_TEXT_RE:  # the company named in the post itself beats the author's headline
        cm = rx.search(text[:600])
        if cm and cm.group(1).lower() not in ("we", "our", "the", "hiring", "urgent", "company"):
            co = cm.group(1).strip(" .,|*")
            break
    if not co:
        cm = re.search(r"(?:\bat\b|@)\s*([A-Z][\w&.'-]*(?:[ \t]+[A-Z][\w&.'-]*){0,3})", info or "")
        if cm:
            co = cm.group(1).strip(" .,|")
    co_from = "post" if co else ""
    if not co and clean(a.get("type")).lower() == "company":
        co, co_from = name, "page"
    posted = it.get("postedAt") or {}
    emails = sorted(set(e.rstrip(".") for e in EMAIL_RE.findall(text)))
    return {
        "source": "LinkedIn post", "title": role, "company": co or name, "company_known": bool(co),
        "location": "", "url": url, "apply_url": url,
        "posted": clean(posted.get("date")) if isinstance(posted, dict) else clean(posted),
        "description": text, "is_remote": bool(re.search(r"\bremote\b|work from home|wfh", text, re.I)),
        "experience_text": "", "salary": "", "skills": "", "emails": ", ".join(emails),
        "recruiter_name": name, "recruiter_title": info, "recruiter_url": clean(a.get("linkedinUrl")),
    }


def score_post(job, tab, base):
    """Like score_job, but for free-text hiring posts. Returns (score, matched, drop_reason)."""
    text = job["description"].lower()
    if not HIRING_RE.search(text):
        return 0, [], "not a hiring post"
    if SEEKER_RE.search(text):
        return 0, [], "job-seeker post"
    if SPAM_RE.search(text):
        return 0, [], "internship, fresher or referral-farming post"
    if IMMEDIATE_RE.search(text):
        return 0, [], "immediate joiners only"
    if ROUNDUP_RE.search(text):
        return 0, [], "round-up of several companies"
    if PROMO_RE.search(text):
        return 0, [], "agency advert, not an opening"
    if not any(contains(text, w) for w in tab.get("post_must_have_any", [])):
        return 0, [], "off-target stack"
    head = re.sub(r"[-\u2013]", " ", text[:160])  # the post's headline usually names the role
    for w in base["avoid_in_title"]:
        if contains(job["title"].lower(), w) or contains(head, w.replace("-", " ")):
            return 0, [], f"role has '{w.strip()}'"
    if NONTECH_RE.search(text[:200]):
        return 0, [], "not an engineering role"

    lo, hi = parse_experience(job["description"][:2500])
    exp = base["experience"]
    if lo is not None and lo > exp["max"]:
        return 0, [], f"needs {lo}+ years"
    if hi is not None and hi < exp["min"]:
        return 0, [], f"for {hi} years or less"
    if lo is not None:
        job["experience_text"] = f"{lo}-{hi} yrs" if hi is not None else f"{lo}+ yrs"

    targets = []
    for c in base["cities"]:
        targets += [c.lower()] + CITY_ALIASES.get(c.lower(), [])
    if FOREIGN_RE.search(text):
        found_in = [c for c in base["cities"] if any(contains(text, t) for t in [c.lower()] + CITY_ALIASES.get(c.lower(), []))]
        if not found_in and not re.search(r"\bindia\b", text):
            return 0, [], "outside India"
    found = [c for c in base["cities"] if any(contains(text, t) for t in [c.lower()] + CITY_ALIASES.get(c.lower(), []))]
    remote = job["is_remote"] or "pan india" in text
    if found:
        job["location"] = ", ".join(found)
    elif remote and base.get("include_remote"):
        job["location"] = "Remote"
    else:
        others = [c for c in OTHER_CITIES if contains(text, c)]
        if others:
            return 0, [], "other city"
        if FOREIGN_RE.search(text):
            return 0, [], "outside India"

    raw, matched = 0, []
    for word, weight in base["keywords"].items():
        if contains(text, word.strip()):
            raw += weight
            matched.append(word.strip())
    for word, penalty in base["avoid_in_text"].items():
        if contains(text, word):
            raw += penalty
    level, notes, why = post_trust(job)
    if why:
        return 0, [], "low trust"
    job["trust"], job["trust_notes"] = level, notes
    if level == "High":
        raw += 6
    if job["emails"]:
        raw += 4  # an email to write to is worth a lot for these
    best = sum(sorted(base["keywords"].values(), reverse=True)[:6])
    score = max(0, min(100, round(25 + 75 * raw / best)))
    return score, matched, None


# ---------------------------------------------------------------- main

def sample_rows(tab):
    """Offline sample so the page can be tested without any network."""
    sample = {
        "shreyash-networking": [
            ("Network Software Engineer - SD-WAN", "Example Networks", "Bengaluru",
             "Build IPsec and BGP features in Python on Linux and OpenWrt devices. Hybrid, 3 days in office. 2-5 years."),
            ("NOC Engineer L1", "Example Telecom", "Noida", "24x7 NOC monitoring, CCNA."),
        ],
        "shreyash-backend": [
            ("Python Backend Developer", "Example Fintech", "Pune",
             "FastAPI, asyncio, Kafka, PostgreSQL, Docker. 2-4 years of experience."),
        ],
        "akanksha-java": [
            ("Java Spring Boot Developer", "Example Payments", "Gurugram",
             "Java 17, Spring Boot microservices, Kafka, Redis, MySQL, JWT. 3-5 years."),
        ],
    }
    if tab.get("kind") == "posts":
        items = [
            {"type": "post", "linkedinUrl": f"https://www.linkedin.com/posts/example_{tab['id']}_1",
             "content": "We're hiring! Java Developer (Spring Boot, Microservices, Kafka) in Gurugram. 3-5 years. "
                        "Send your resume to jobs@example.com",
             "author": {"name": "Riya Sharma", "info": "Talent Acquisition at Example Fintech",
                        "linkedinUrl": "https://www.linkedin.com/in/example"}, "postedAt": {"date": TODAY}},
            {"type": "post", "linkedinUrl": f"https://www.linkedin.com/posts/example_{tab['id']}_2",
             "content": "#OpenToWork I am looking for a new job as a Java developer.", "author": {"name": "A Seeker"}},
        ]
        return [r for r in (post_to_row(it) for it in items) if r]
    out = []
    for i, (t, c, loc, d) in enumerate(sample.get(tab["id"], [])):
        out.append({"source": "Sample", "title": t, "company": c, "location": loc,
                    "url": f"https://example.com/{tab['id']}/{i}", "apply_url": f"https://example.com/{tab['id']}/{i}",
                    "posted": TODAY, "description": d, "is_remote": False,
                    "experience_text": "", "salary": "", "skills": "", "emails": ""})
    return out


def main():
    use_sample = "--sample" in sys.argv
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv[:-1] else ""
    DATA_DIR.mkdir(exist_ok=True)
    old = {"jobs": []}
    if JOBS_FILE.exists():
        try:
            old = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            log("jobs.json was unreadable; starting fresh")

    cutoff = (NOW - timedelta(days=SETTINGS["keep_days"])).date().isoformat()
    kept = [j for j in old.get("jobs", []) if j.get("first_seen", "") >= cutoff]
    known_ids = {(j["tab"], j["id"]) for j in kept}
    known_fp = {(j["tab"], fingerprint(j["title"], j["company"])) for j in kept}
    known_fp |= {(j["tab"], "mail:" + e) for j in kept if j.get("source") == "LinkedIn post"
                 for e in (j.get("emails") or "").lower().split(", ") if e}

    run_log, new_jobs = [], []
    tabs_by_id = {t["id"]: t for t in CONFIG["tabs"]}
    for tab in CONFIG["tabs"]:
        if only and tab["id"] not in only.split(","):
            continue  # --only <tab>: refresh just that tab, keep everything else as it was
        is_posts = tab.get("kind") == "posts"
        base = tabs_by_id.get(tab.get("base_tab"), tab)
        if use_sample:
            rows, errors = sample_rows(tab), []
        elif is_posts:
            rows, errors = fetch_linkedin_posts(tab)
        else:
            rows, errors = fetch_jobspy(tab)
            n_rows, n_err = fetch_naukri(tab)
            rows += n_rows
            errors += n_err
            x_rows, x_err = fetch_extra(tab)
            rows += x_rows
            errors += x_err
            r_rows, r_err = fetch_linkedin_recruiters(tab)
            rows = r_rows + rows  # recruiter version first, so it wins duplicate checks
            errors += r_err

        candidates, dropped = [], {}
        for job in rows:
            jid = job_id(job["url"], job["title"], job["company"])
            fp = fingerprint(job["title"], job["company"])
            fps = [fp]
            if is_posts:  # reposts of the same text, or the same role at the same company, count as one
                fps.append("post:" + hashlib.sha1(re.sub(r"\W+", "", job["description"].lower())[:300].encode()).hexdigest()[:16])
                fps += ["mail:" + e for e in (job.get("emails") or "").lower().split(", ") if e]  # same email = same opening
            if (tab["id"], jid) in known_ids or any((tab["id"], f) in known_fp for f in fps):
                continue
            if is_posts:
                score, matched, reason = score_post(job, tab, base)
                job["work_mode"] = work_mode(job)
            else:
                job["work_mode"] = work_mode(job)
                score, matched, reason = score_job(job, tab)
            if reason:
                dropped[reason] = dropped.get(reason, 0) + 1
                continue
            known_ids.add((tab["id"], jid))
            known_fp.update((tab["id"], f) for f in fps)
            job.pop("exp_min", None)
            job.pop("exp_max", None)
            job.update({
                "id": jid, "tab": tab["id"], "first_seen": TODAY,
                "keyword_score": score, "matched": matched,
                "description": job["description"][:4000],
            })
            candidates.append(job)

        candidates.sort(key=lambda j: j["keyword_score"], reverse=True)
        picked = candidates[: SETTINGS["max_new_per_tab_per_day"]]
        new_jobs += picked
        run_log.append({
            "tab": tab["id"], "fetched": len(rows), "new": len(picked),
            "dropped": dropped, "errors": [e[:220] for e in errors[:12]],
        })
        log(f"{tab['id']}: fetched {len(rows)}, new {len(picked)}, errors {len(errors)}")

    usage = old.get("hunter_usage") or {}
    if not use_sample:
        hunter_notes = find_recruiter_emails(new_jobs, usage)
        if hunter_notes and run_log:
            run_log[-1]["errors"] += [n[:220] for n in hunter_notes[:4]]

    if only:
        # A one-tab refresh doesn't count as the daily search: keep the old time and other tabs' notes.
        run_log += [r for r in old.get("run_log", []) if r.get("tab") not in only.split(",")]
    out = {
        "hunter_usage": usage,
        "updated_at": old.get("updated_at") if only and old.get("updated_at") else NOW.isoformat(timespec="minutes"),
        "date": old.get("date") if only and old.get("date") else TODAY,
        "tabs": [{"id": t["id"], "label": t["label"], "person": t["person"],
                  "full_name": t.get("full_name", t["person"]), "cv_link": t.get("cv_link", ""),
                  "kind": t.get("kind", "jobs"), "base_tab": t.get("base_tab", t["id"])} for t in CONFIG["tabs"]],
        "run_log": run_log,
        "jobs": new_jobs + kept,
    }
    JOBS_FILE.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"saved {len(out['jobs'])} jobs ({len(new_jobs)} new) to {JOBS_FILE}")


if __name__ == "__main__":
    main()
