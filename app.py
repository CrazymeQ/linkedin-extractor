"""LinkedIn Job Extractor - tiny local web app.

Run:  python app.py   (then open http://127.0.0.1:5000)
Scrapes public LinkedIn job listings (no login, no API key) and saves a CSV.
"""
import csv, logging, threading, time, uuid, webbrowser
from datetime import datetime
from pathlib import Path

import os
from flask import Flask, jsonify, request, send_from_directory, render_template

from extractor.scraper import LinkedInScraper
from extractor.enrichment import JobEnricher

HERE = Path(__file__).parent
RESULTS = HERE / "results"
RESULTS.mkdir(exist_ok=True)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
COLUMNS = ["job_title", "company_name", "job_location", "posted_date", "job_url",
           "recruiter_contact", "job_description", "search_keywords", "search_location"]

app = Flask(__name__)
JOBS = {}  # run_id -> state
logging.basicConfig(level=logging.INFO)


def run_search(run_id, p):
    st = JOBS[run_id]
    stop = lambda: st["stop"]
    try:
        scraper = LinkedInScraper(user_agent=UA, min_delay=3, max_delay=6)
        filters = {"f_TPR": p["posted"], "f_JT": ",".join(p["job_types"]),
                   "f_WT": ",".join(p["workplace"]), "f_E": ",".join(p["levels"])}
        all_jobs = []
        for kw in p["keywords"]:
            if stop():
                break
            st["msg"] = f"Searching '{kw}'..."
            def on_page(pg, total, n, kw=kw):
                st["msg"] = f"'{kw}': page {pg}/{total} ({len(all_jobs) + n} jobs so far)"
            all_jobs += scraper.scrape_jobs(kw, p["location"], p["pages"], filters,
                                            should_stop=stop, on_page=on_page)
        scraper.close()
        seen, uniq = set(), []
        for j in all_jobs:                      # dedupe by job id / url
            k = j.get("job_id") or j.get("job_url")
            if k and k not in seen:
                seen.add(k); uniq.append(j)
        if p["enrich"] and uniq and not stop():
            st["msg"] = f"Fetching full descriptions (0/{len(uniq)})..."
            enr = JobEnricher(user_agent=UA)
            def cb(done, total):
                st["msg"] = f"Fetching full descriptions ({done}/{total})..."
                st["progress"] = done / total
                if stop(): raise RuntimeError("stopped")
            try:
                uniq = enr.enrich_jobs(uniq, progress_callback=cb)
            except RuntimeError:
                pass
            enr.close()
        name = f"jobs_{datetime.now():%Y%m%d_%H%M%S}.csv"
        with open(RESULTS / name, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
            w.writeheader(); w.writerows(uniq)
        if not uniq:
            st.update(done=True, count=0, msg="No jobs found. Try a simpler job title, a broader location (e.g. just the country), or remove some filters. If it keeps happening, LinkedIn may be limiting you: wait 15 minutes.")
            return
        st.update(done=True, file=name, count=len(uniq), jobs=uniq[:200],
                  msg=f"Done. {len(uniq)} jobs saved." + (" (stopped early)" if stop() else ""))
    except Exception as e:
        st.update(done=True, error=str(e), msg=f"Error: {e}")


@app.post("/start")
def start():
    d = request.get_json()
    kws = [k.strip() for k in d.get("keywords", "").replace("\n", ",").split(",") if k.strip()]
    if not kws:
        return jsonify(error="Enter at least one job title"), 400
    p = dict(keywords=kws, location=d.get("location", "").strip(),
             pages=max(1, min(int(d.get("pages", 3)), 20)), posted=d.get("posted", ""),
             job_types=d.get("job_types", []), workplace=d.get("workplace", []),
             levels=d.get("levels", []), enrich=bool(d.get("enrich", True)))
    rid = uuid.uuid4().hex[:8]
    JOBS[rid] = dict(done=False, stop=False, msg="Starting...", progress=0)
    threading.Thread(target=run_search, args=(rid, p), daemon=True).start()
    return jsonify(id=rid)


@app.get("/status/<rid>")
def status(rid):
    return jsonify(JOBS.get(rid, {"error": "unknown run"}))


@app.post("/stop/<rid>")
def stop(rid):
    if rid in JOBS: JOBS[rid]["stop"] = True
    return jsonify(ok=True)


@app.get("/download/<name>")
def download(name):
    return send_from_directory(RESULTS, name, as_attachment=True)


@app.post("/quit")
def quit_app():
    threading.Timer(0.5, lambda: os._exit(0)).start()
    return jsonify(ok=True)


@app.get("/")
def index():
    return render_template("index.html")


if __name__ == "__main__":
    url = "http://127.0.0.1:5000"
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    print(f"\nLinkedIn Job Extractor running at {url}  (Ctrl+C to quit)\n")
    app.run(host="127.0.0.1", port=5000, debug=False)
