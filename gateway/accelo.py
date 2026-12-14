"""Real Accelo data for the gateway, served in the mock API's shapes.

A background thread mirrors the Accelo records Omni-brain uses into memory every few
minutes (open tickets plus those closed in the last 90 days, projects, milestones,
active tasks, staff, companies). Requests are answered from that mirror with the same
filters, sorting and paging as the hackathon mock, so the backend needs no changes.

Read-only: the OAuth token is requested with scope read(all), and the gateway refuses
POST/PUT/DELETE on Accelo paths.
"""

import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import requests
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

log = logging.getLogger("gateway.accelo")
router = APIRouter(prefix="/api/v0")

DEPLOYMENT = re.sub(r"^https?://", "", os.getenv("ACCELO_DEPLOYMENT", "").strip()).split(".")[0].strip("/")
CLIENT_ID = os.getenv("ACCELO_CLIENT_ID", "").strip()
CLIENT_SECRET = os.getenv("ACCELO_CLIENT_SECRET", "").strip()
REFRESH_SECONDS = int(os.getenv("ACCELO_REFRESH_SECONDS", "300"))
CLOSED_DAYS = int(os.getenv("ACCELO_CLOSED_TICKET_DAYS", "90"))
LOCAL_TZ = ZoneInfo(os.getenv("ACCELO_TIMEZONE", "America/New_York"))
BASE = f"https://{DEPLOYMENT}.api.accelo.com"

ISSUE_STATUSES = ("open", "inprogress", "resolved", "closed")
TASK_STATUSES = ("pending", "inprogress", "complete")
PRIORITY = {"Critical": "urgent", "High": "high", "Medium": "normal", "Low": "low", "None": "low"}


def enabled():
    return bool(DEPLOYMENT and CLIENT_ID and CLIENT_SECRET)


class Client:
    def __init__(self):
        self.token = None
        self.expires = 0.0
        self.session = requests.Session()

    def auth(self):
        if self.token and time.time() < self.expires - 3600:
            return self.token
        r = self.session.post(f"{BASE}/oauth2/v0/token", auth=(CLIENT_ID, CLIENT_SECRET),
                              data={"grant_type": "client_credentials", "scope": "read(all)"}, timeout=30)
        r.raise_for_status()
        body = r.json()
        self.token, self.expires = body["access_token"], time.time() + int(body.get("expires_in", 3600))
        return self.token

    def get(self, path, **params):
        for attempt in range(3):
            r = self.session.get(f"{BASE}/api/v0/{path}", params=params, timeout=60,
                                 headers={"Authorization": f"Bearer {self.auth()}"})
            if r.status_code == 401:
                self.token = None
            elif r.status_code == 429:
                time.sleep(10 * (attempt + 1))
            else:
                r.raise_for_status()
                return r.json()["response"]
        r.raise_for_status()

    def all(self, path, fields, filters=None):
        items, page = [], 0
        while True:
            params = {"_limit": 100, "_page": page, "_fields": fields}
            if filters:
                params["_filters"] = filters
            batch = self.get(path, **params) or []
            items.extend(batch)
            if len(batch) < 100:
                return items
            page += 1


def num(value):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n or None


def ts(value):
    """Accelo epoch seconds -> ISO UTC timestamp."""
    n = num(value)
    return datetime.fromtimestamp(n, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if n else None


def day(value):
    """Accelo epoch seconds -> local calendar date."""
    n = num(value)
    return datetime.fromtimestamp(n, LOCAL_TZ).date().isoformat() if n else None


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")


class Mirror:
    def __init__(self):
        self.client = Client()
        self.lock = threading.Lock()
        self.data = None
        self.refreshed_at = None
        self.error = None

    def start(self):
        threading.Thread(target=self.loop, name="accelo-mirror", daemon=True).start()

    def loop(self):
        while True:
            try:
                self.refresh()
            except Exception as error:  # keep serving the last good copy
                self.error = f"{type(error).__name__}: {error}"
                log.exception("Accelo refresh failed")
            time.sleep(REFRESH_SECONDS)

    def refresh(self):
        c = self.client
        started = time.time()
        lookups = {
            "status": {s["id"]: s for s in c.get("issues/statuses", _limit=100)},
            "priority": {p["id"]: p["title"] for p in c.get("issues/priorities", _limit=100)},
            "class": {k["id"]: k["title"] for k in c.get("issues/classes", _limit=100)},
        }
        staff_raw = c.all("staff", "firstname,surname,standing,position,email")
        since = int(time.time()) - CLOSED_DAYS * 86400
        issue_fields = ("title,description,standing,status,issue_priority,class,assignee,against_type,against_id,"
                        "company,affiliation,date_opened,date_submitted,date_resolved,date_closed")
        issues_raw = c.all("issues", issue_fields, "standing_not(closed)")
        issues_raw += c.all("issues", issue_fields, f"standing(closed),date_closed_after({since})")
        jobs_raw = c.all("jobs", "title,standing,against_type,against_id,company,manager,date_started,"
                                 "date_commenced,date_due,date_completed", "standing_not(inactive)")
        milestones_raw = c.all("milestones", "title,standing,job,date_commenced,date_started,date_due,date_completed")
        tasks_raw = c.all("tasks", "title,description,standing,against_type,against_id,job,milestone,assignee,"
                                   "date_due,date_completed,budgeted", "standing_not(inactive)")
        companies_raw = c.all("companies", "name,standing,website,phone,date_created")
        self.data = build(lookups, staff_raw, issues_raw, jobs_raw, milestones_raw, tasks_raw, companies_raw)
        self.refreshed_at = datetime.now(timezone.utc)
        self.error = None
        log.info("Accelo mirror refreshed in %.1fs: %s", time.time() - started,
                 {k: len(v) for k, v in self.data.items() if isinstance(v, list)})

    def get(self):
        if self.data is None:
            raise HTTPException(503, f"Accelo data is still loading{': ' + self.error if self.error else ''}")
        return self.data


def build(lookups, staff_raw, issues_raw, jobs_raw, milestones_raw, tasks_raw, companies_raw):
    staff = [{
        "id": int(s["id"]), "firstname": s.get("firstname"), "surname": s.get("surname"),
        "name": " ".join(p for p in (s.get("firstname"), s.get("surname")) if p),
        "position": s.get("position"), "email": s.get("email"), "standing": s.get("standing"),
    } for s in staff_raw]
    staff_name = {s["id"]: s["name"] for s in staff}

    issues = []
    for i in issues_raw:
        status_row = lookups["status"].get(str(i.get("status")), {})
        standing = i.get("standing")
        if standing == "closed":
            status = "closed"
        elif standing == "resolved":
            status = "resolved"
        elif (status_row.get("title") or "").lower() == "open" or standing == "submitted":
            status = "open"
        else:
            status = "inprogress"  # Waiting and any other open-standing custom status
        company_id = num(i.get("company")) or (num(i.get("against_id")) if i.get("against_type") == "company" else None)
        assignee = num(i.get("assignee"))
        issues.append({
            "id": int(i["id"]), "title": i.get("title") or "", "description": i.get("description") or "",
            "status": status, "status_title": status_row.get("title"),
            "standing": "closed" if standing in ("closed", "resolved") else "open",
            "priority": PRIORITY.get(lookups["priority"].get(str(i.get("issue_priority"))), "normal"),
            "class": lookups["class"].get(str(i.get("class"))) or "",
            "against_type": i.get("against_type"), "against_id": company_id, "company_id": company_id,
            "contact_id": num(i.get("affiliation")), "contact_name": None,
            "assignee": assignee, "assignee_name": staff_name.get(assignee),
            "device_hostname": None,
            "date_opened": ts(i.get("date_opened")) or ts(i.get("date_submitted")) or "",
            "date_submitted": ts(i.get("date_submitted")),
            "date_resolved": ts(i.get("date_resolved")), "date_closed": ts(i.get("date_closed")),
            "response_minutes": None, "resolution_minutes": None, "sla_response_breached": False,
            "source": "accelo",
        })

    job_status = {"pending": "active", "active": "active", "paused": "on_hold", "complete": "completed", "closed": "completed"}
    jobs = []
    for j in jobs_raw:
        company_id = num(j.get("company")) or (num(j.get("against_id")) if j.get("against_type") == "company" else None)
        status = job_status.get(j.get("standing"), "active")
        jobs.append({
            "id": int(j["id"]), "title": j.get("title") or "", "description": "",
            "against_type": "company", "against_id": company_id, "company_id": company_id,
            "manager": num(j.get("manager")), "status": status,
            "standing": "closed" if status == "completed" else "open",
            "date_started": day(j.get("date_commenced")) or day(j.get("date_started")),
            "date_due": day(j.get("date_due")), "date_completed": day(j.get("date_completed")),
            "source": "accelo",
        })
    job_company = {j["id"]: j["company_id"] for j in jobs}

    milestones = [{
        "id": int(m["id"]), "title": m.get("title") or "", "against_type": "job",
        "against_id": num(m.get("job")), "job_id": num(m.get("job")),
        "company_id": job_company.get(num(m.get("job"))),
        "date_commenced": day(m.get("date_commenced")) or day(m.get("date_started")),
        "date_due": day(m.get("date_due")), "date_completed": day(m.get("date_completed")),
        "source": "accelo",
    } for m in milestones_raw if num(m.get("job")) in job_company]

    task_status = {"pending": "pending", "started": "inprogress", "paused": "inprogress", "complete": "complete"}
    tasks = []
    for t in tasks_raw:
        job_id = num(t.get("job"))
        status = task_status.get(t.get("standing"), "pending")
        assignee = num(t.get("assignee"))
        budget = num(t.get("budgeted"))
        tasks.append({
            "id": int(t["id"]), "title": t.get("title") or "", "description": t.get("description") or "",
            "against_type": t.get("against_type"), "against_id": num(t.get("against_id")),
            "milestone_id": num(t.get("milestone")), "job_id": job_id, "company_id": job_company.get(job_id),
            "assignee": assignee, "assignee_name": staff_name.get(assignee),
            "status": status, "standing": "closed" if status == "complete" else "open",
            "date_due": day(t.get("date_due")), "date_completed": day(t.get("date_completed")),
            "time_allocated_minutes": budget // 60 if budget else None,
            "source": "accelo",
        })

    used = {i["company_id"] for i in issues} | set(job_company.values())
    companies = [{
        "id": int(c["id"]), "name": c.get("name") or "", "slug": slug(c.get("name")),
        "standing": c.get("standing"), "status": c.get("standing"),
        "website": c.get("website"), "phone": c.get("phone"), "industry": None, "city": None,
        "employee_count": None, "core_plan": None, "service_plans": [],
        "sla_response_minutes": None, "sla_resolution_hours": None, "account_manager": None,
        "date_created": ts(c.get("date_created")), "comments": None, "source": "accelo",
    } for c in companies_raw if c.get("standing") == "active" or num(c.get("id")) in used]
    companies.sort(key=lambda c: c["name"].casefold())

    return {"staff": staff, "issues": issues, "jobs": jobs, "milestones": milestones,
            "tasks": tasks, "companies": companies}


mirror = Mirror()


# ------------------------------------------------------------------ mock-compatible reads

def page_args(limit: int = Query(50, alias="_limit", ge=1, le=100), page: int = Query(0, alias="_page", ge=0)):
    return limit, page


def envelope(response, message="Everything executed fine, no problems", **extra):
    return {"meta": {"status": "ok", "message": message, **extra}, "response": response}


def listed(items, limit, page, what):
    chunk = items[page * limit:(page + 1) * limit]
    return envelope(chunk, f"Returned {len(chunk)} of {len(items)} {what}", total=len(items), page=page, limit=limit)


def one(items, item_id, what):
    for item in items:
        if item["id"] == item_id:
            return item
    raise HTTPException(404, f"{what} {item_id} not found")


def csv(value):
    return [v.strip() for v in value.split(",") if v.strip()] if value else None


def today():
    return datetime.now(LOCAL_TZ).date().isoformat()


def task_view(t):
    return {**t, "overdue": t["status"] != "complete" and t["date_due"] is not None and t["date_due"] < today()}


def job_view(j, d):
    tasks = [t for t in d["tasks"] if t["job_id"] == j["id"]]
    done = sum(1 for t in tasks if t["status"] == "complete")
    return {**j, "task_count": len(tasks), "tasks_complete": done,
            "percent_complete": round(100 * done / len(tasks)) if tasks else 0}


def milestone_view(m, d):
    tasks = [t for t in d["tasks"] if t["milestone_id"] == m["id"]]
    done = sum(1 for t in tasks if t["status"] == "complete")
    status = ("complete" if tasks and done == len(tasks)
              else "pending" if not any(t["status"] != "pending" for t in tasks) else "inprogress")
    return {**m, "status": status, "task_count": len(tasks)}


@router.get("/companies")
def list_companies(request: Request, q: str | None = None, service_plan: str | None = None, industry: str | None = None):
    limit, page = page_args(*_paging(request))
    items = mirror.get()["companies"]
    if q:
        items = [c for c in items if q.lower() in c["name"].lower()]
    if service_plan:
        items = [] if service_plan.lower() != "none" else items  # service plans are not mirrored yet
    if industry:
        items = []
    return listed(items, limit, page, "companies")


@router.get("/companies/{company_id}")
def get_company(company_id: int):
    return envelope(one(mirror.get()["companies"], company_id, "Company"))


@router.get("/issues")
def list_issues(request: Request, company_id: int | None = None, status: str | None = None,
                standing: str | None = None, assignee: int | None = None, priority: str | None = None,
                issue_class: str | None = Query(None, alias="class"), date_opened_after: str | None = None,
                date_opened_before: str | None = None, q: str | None = None):
    limit, page = page_args(*_paging(request))
    items = mirror.get()["issues"]
    if company_id is not None:
        items = [i for i in items if i["against_id"] == company_id]
    statuses = csv(status)
    if statuses:
        bad = [s for s in statuses if s not in ISSUE_STATUSES]
        if bad:
            raise HTTPException(400, f"Unknown status {bad}. Use one of {list(ISSUE_STATUSES)}")
        items = [i for i in items if i["status"] in statuses]
    if standing:
        items = [i for i in items if i["standing"] == standing]
    if assignee is not None:
        items = [i for i in items if i["assignee"] == assignee]
    if priority:
        items = [i for i in items if i["priority"] == priority]
    if issue_class:
        items = [i for i in items if i["class"].lower() == issue_class.lower()]
    if date_opened_after:
        items = [i for i in items if i["date_opened"] >= date_opened_after]
    if date_opened_before:
        items = [i for i in items if i["date_opened"] < date_opened_before]
    if q:
        ql = q.lower()
        items = [i for i in items if ql in i["title"].lower() or ql in i["description"].lower()]
    items = sorted(items, key=lambda i: (i["date_opened"], i["id"]), reverse=True)
    return listed(items, limit, page, "issues")


@router.get("/issues/{issue_id}")
def get_issue(issue_id: int):
    return envelope(one(mirror.get()["issues"], issue_id, "Issue"))


@router.get("/jobs")
def list_jobs(request: Request, company_id: int | None = None, status: str | None = None, title: str | None = None):
    limit, page = page_args(*_paging(request))
    d = mirror.get()
    items = d["jobs"]
    if company_id is not None:
        items = [j for j in items if j["company_id"] == company_id]
    if status:
        items = [j for j in items if j["status"] == status]
    if title:
        items = [j for j in items if title.lower() in j["title"].lower()]
    return listed([job_view(j, d) for j in items], limit, page, "jobs")


@router.get("/jobs/{job_id}")
def get_job(job_id: int):
    d = mirror.get()
    return envelope(job_view(one(d["jobs"], job_id, "Job"), d))


@router.get("/milestones")
def list_milestones(request: Request, job_id: int | None = None, company_id: int | None = None, status: str | None = None):
    limit, page = page_args(*_paging(request))
    d = mirror.get()
    items = d["milestones"]
    if job_id is not None:
        items = [m for m in items if m["job_id"] == job_id]
    if company_id is not None:
        items = [m for m in items if m["company_id"] == company_id]
    views = [milestone_view(m, d) for m in items]
    if status:
        views = [m for m in views if m["status"] == status]
    return listed(views, limit, page, "milestones")


@router.get("/tasks")
def list_tasks(request: Request, job_id: int | None = None, milestone_id: int | None = None,
               company_id: int | None = None, status: str | None = None, assignee: int | None = None,
               overdue: bool | None = None):
    limit, page = page_args(*_paging(request))
    items = mirror.get()["tasks"]
    if job_id is not None:
        items = [t for t in items if t["job_id"] == job_id]
    if milestone_id is not None:
        items = [t for t in items if t["milestone_id"] == milestone_id]
    if company_id is not None:
        items = [t for t in items if t["company_id"] == company_id]
    statuses = csv(status)
    if statuses:
        bad = [s for s in statuses if s not in TASK_STATUSES]
        if bad:
            raise HTTPException(400, f"Unknown status {bad}. Use one of {list(TASK_STATUSES)}")
        items = [t for t in items if t["status"] in statuses]
    if assignee is not None:
        items = [t for t in items if t["assignee"] == assignee]
    views = [task_view(t) for t in items]
    if overdue is not None:
        views = [t for t in views if t["overdue"] == overdue]
    views.sort(key=lambda t: (t["date_due"] or "", t["id"]))
    return listed(views, limit, page, "tasks")


@router.get("/tasks/{task_id}")
def get_task(task_id: int):
    return envelope(task_view(one(mirror.get()["tasks"], task_id, "Task")))


@router.get("/staff")
def list_staff(request: Request):
    limit, page = page_args(*_paging(request))
    return listed([s for s in mirror.get()["staff"] if s["standing"] == "active"], limit, page, "staff")


@router.get("/staff/{staff_id}")
def get_staff(staff_id: int):
    return envelope(one(mirror.get()["staff"], staff_id, "Staff member"))


@router.api_route("/{path:path}", methods=["POST", "PUT", "PATCH", "DELETE"])
def refuse_writes(path: str):
    return JSONResponse({"meta": {"status": "forbidden", "message":
                        "Omni-brain is connected to Accelo read-only; changes must be made in Accelo."}},
                        status_code=403)


def _paging(request: Request):
    """Read _limit/_page with the mock's defaults and bounds."""
    try:
        limit = int(request.query_params.get("_limit", 50))
        page = int(request.query_params.get("_page", 0))
    except ValueError:
        raise HTTPException(400, "_limit and _page must be numbers")
    if not 1 <= limit <= 100 or page < 0:
        raise HTTPException(400, "_limit must be 1 to 100 and _page 0 or more")
    return limit, page


def counts():
    d = mirror.data or {}
    return {
        "companies": len(d.get("companies", [])), "issues": len(d.get("issues", [])),
        "jobs": len(d.get("jobs", [])), "milestones": len(d.get("milestones", [])),
        "tasks": len(d.get("tasks", [])), "staff": len(d.get("staff", [])),
    }
