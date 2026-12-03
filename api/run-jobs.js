// Vercel Cron calls this once a day (see "crons" in vercel.json) to start the
// "Daily jobs" GitHub Actions workflow. GitHub's own schedule is often hours late;
// a workflow_dispatch call starts within a minute.
//
// Needs two Environment Variables in the Vercel project (Settings -> Environment Variables):
//   GH_DISPATCH_TOKEN  fine-grained GitHub token, job-shortlist repo only, "Actions: Read and write"
//   CRON_SECRET        any long random string; Vercel Cron sends it, so strangers can't trigger runs
module.exports = async (req, res) => {
  const secret = process.env.CRON_SECRET;
  if (!secret || req.headers.authorization !== `Bearer ${secret}`) {
    return res.status(401).json({ ok: false, error: "unauthorized" });
  }
  const token = process.env.GH_DISPATCH_TOKEN;
  if (!token) return res.status(500).json({ ok: false, error: "GH_DISPATCH_TOKEN is not set" });

  const r = await fetch(
    "https://api.github.com/repos/shreyashtiwari06/job-shortlist/actions/workflows/daily-jobs.yml/dispatches",
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "job-shortlist-cron",
      },
      body: JSON.stringify({ ref: "main", inputs: { source: "vercel-cron" } }),
    }
  );
  if (r.status === 204) return res.status(200).json({ ok: true, started: new Date().toISOString() });
  const text = await r.text();
  console.error("GitHub dispatch failed", r.status, text);
  return res.status(502).json({ ok: false, status: r.status, error: text.slice(0, 300) });
};
