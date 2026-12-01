import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

TOKEN_URL = "https://sso.earthlink.iq/auth/realms/globaltek/protocol/openid-connect/token"
CLIENT_ID = "gtk-client"
BOARD_VIEW_URL = "https://fmsapi.el.earthlink.iq/api/tasks/tasks/board-view"
TASK_DETAIL_URL = "https://fmsapi.el.earthlink.iq/api/tasks/tasks"

SABAH_GROUP_ID = "760cb42f-796d-753d-154d-6d22a88b3244"  # GT-FTTH Fiber Maintenance (Sabah)
FOC_GROUP_ID = "3874629e-d2a3-4aeb-b145-d0cc44dce80c"    # FM FOC Maintenance

FOC_NAJAF_GOVERNORATE_IDS = [
    "9efa6a8e-986b-450b-b9c6-128013e09c55",
]

FOC_NAJAF_DISTRICT_IDS = [
    "587577b0-3727-4130-a981-b48e6f8e25f4",
    "7eeac991-3874-486e-8b28-ee4753c9e793",
    "969bc7b7-bdc5-4fe0-b7a7-72c847dcf6d7",
    "9e6928d6-eabc-4eb6-b01a-56640a62b01b",
    "a3f18abf-5c54-4260-9105-853ebfa3b11d",
]

CACHE_FILE = "board_cache.json"
BOARD_DATA_FILE = "tasks_board.json"
BAGHDAD_TZ = timezone(timedelta(hours=3))

TARGET_STAGES = {
    "new": "New",
    "assigned": "Assigned",
    "accepted": "Accepted",
    "processing": "Processing",
    "done": "Done",
}


def get_access_token_by_password(username: str, password: str) -> str:
    data = urllib.parse.urlencode({
        "grant_type": "password",
        "client_id": CLIENT_ID,
        "username": username,
        "password": password,
        "scope": "openid profile email",
    }).encode("utf-8")

    req = urllib.request.Request(
        TOKEN_URL,
        data=data,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "https://globaltek.go2field.iq",
            "Referer": "https://globaltek.go2field.iq/",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"فشل تسجيل الدخول المباشر ({e.code}): {err_body}") from e

    token = payload.get("access_token")
    if not token:
        raise RuntimeError("لم يتم استلام access_token من سيرفر المصادقة")
    return token


def _request_board_view(access_token: str, params: list[tuple[str, str]]) -> list[dict]:
    url = f"{BOARD_VIEW_URL}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            "Origin": "https://globaltek.go2field.iq",
            "Referer": "https://globaltek.go2field.iq/",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return data.get("items", [])


def fetch_tasks(access_token: str) -> list[dict]:
    all_items: list[dict] = []

    sabah_params = [
        ("taskGroups", SABAH_GROUP_ID),
        ("pageSize", "250"),
        ("pageNumber", "1"),
    ]
    all_items.extend(_request_board_view(access_token, sabah_params))

    foc_params = [
        ("taskGroups", FOC_GROUP_ID),
        ("pageSize", "250"),
        ("pageNumber", "1"),
    ]
    for gov_id in FOC_NAJAF_GOVERNORATE_IDS:
        foc_params.append(("governorateIds", gov_id))
    for dist_id in FOC_NAJAF_DISTRICT_IDS:
        foc_params.append(("districtIds", dist_id))

    all_items.extend(_request_board_view(access_token, foc_params))

    return all_items


def _find_desc_in_obj(obj) -> str:
    if isinstance(obj, dict):
        for k in ("description", "taskDescription", "longDescription", "notes", "details", "summary"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                return v.replace("\r\n", "\n").replace("\r", "\n").strip()
        for wrapper_key in ("model", "data", "task", "item", "result"):
            if wrapper_key in obj:
                found = _find_desc_in_obj(obj[wrapper_key])
                if found:
                    return found
    return ""


def fetch_task_description(access_token: str, task_id: str, fallback_task: dict) -> str:
    if task_id:
        url = f"{TASK_DETAIL_URL}/{urllib.parse.quote(str(task_id))}"
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
                "Origin": "https://globaltek.go2field.iq",
                "Referer": "https://globaltek.go2field.iq/",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw_body = resp.read().decode("utf-8", errors="replace")
            detail = json.loads(raw_body)
            desc = _find_desc_in_obj(detail)
            if desc:
                return desc
            print(
                f"[WARN] Task {task_id}: detail response had no description. "
                f"Keys: {list(detail.keys()) if isinstance(detail, dict) else type(detail)}"
            )
        except urllib.error.HTTPError as e:
            err_txt = e.read().decode("utf-8", errors="replace")
            print(f"[WARN] Task {task_id} detail HTTP {e.code} ({url}): {err_txt[:300]}")
        except Exception as e:
            print(f"[WARN] Task {task_id} detail error ({url}): {e}")

    fallback_desc = _find_desc_in_obj(fallback_task)
    if fallback_desc:
        return fallback_desc

    return "-"


def classify_board(task: dict) -> str | None:
    groups_text = " ".join(
        (g.get("displayValue") or "") for g in (task.get("groups") or [])
    ).lower()
    category_text = ((task.get("taskCategory") or {}).get("displayValue") or "").lower()
    combined = f"{groups_text} {category_text}"

    if "foc" in combined:
        return "FOC Maintenance"
    if "sabah" in combined:
        return "Sabah"
    return None


def parse_iso_dt(raw_date: str | None) -> datetime | None:
    if not raw_date or not isinstance(raw_date, str):
        return None
    try:
        cleaned = raw_date.replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(BAGHDAD_TZ)
    except ValueError:
        return None


def format_start_date(raw_date: str | None) -> str:
    if not raw_date:
        return "-"
    dt = parse_iso_dt(raw_date)
    if dt:
        return dt.strftime("%d-%m-%Y %I:%M %p")
    return raw_date


def extract_leader(task: dict) -> str:
    for key in ("leader", "assignee", "assignedTo", "teamLeader"):
        val = task.get(key)
        if isinstance(val, dict) and val.get("displayValue"):
            return val["displayValue"]
        if isinstance(val, str) and val.strip():
            return val.strip()

    assignees = task.get("assignees") or task.get("leaders") or task.get("teams") or []
    if isinstance(assignees, list) and assignees:
        names = [
            a.get("displayValue") if isinstance(a, dict) else str(a)
            for a in assignees
        ]
        names = [n for n in names if n]
        if names:
            return ", ".join(names)

    return "No leader assigned"


def load_json_file(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json_file(path: str, data) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def build_board_card(
    task: dict,
    stage: str,
    board_name: str,
    description: str,
    now_iso: str,
    prev_entry: dict | None,
) -> dict:
    groups_list = [
        g.get("displayValue") for g in (task.get("groups") or []) if g.get("displayValue")
    ]
    raw_start = (
        task.get("startOn")
        or task.get("startDate")
        or task.get("createdDate")
        or task.get("creationDate")
    )
    start_dt = parse_iso_dt(raw_start)
    prev_stage = (prev_entry or {}).get("stage")
    stage_changed_at = (
        now_iso
        if (prev_entry is None or prev_stage != stage)
        else (prev_entry.get("stage_changed_at") or now_iso)
    )

    return {
        "id": str((task.get("self") or {}).get("id") or task.get("taskCode") or ""),
        "code": str(task.get("taskCode") or "-"),
        "stage": stage,
        "board": board_name,
        "board_title": ", ".join(groups_list) if groups_list else board_name,
        "description": (description or "-").strip() or "-",
        "title": str(
            task.get("title")
            or task.get("subject")
            or task.get("reference")
            or task.get("externalReference")
            or ((task.get("self") or {}).get("displayValue"))
            or "-"
        ),
        "type": str(((task.get("taskType") or {}).get("displayValue")) or "-"),
        "category": str(((task.get("taskCategory") or {}).get("displayValue")) or "-"),
        "sites": ", ".join(
            s.get("displayValue") for s in (task.get("sites") or []) if s.get("displayValue")
        ) or "-",
        "leader": extract_leader(task),
        "start_date": format_start_date(raw_start),
        "start_iso": start_dt.isoformat() if start_dt else "",
        "stage_changed_at": stage_changed_at,
        "updated_at": now_iso,
    }


def main() -> None:
    username = os.environ["G2F_USERNAME"].strip()
    password = os.environ["G2F_PASSWORD"]

    access_token = get_access_token_by_password(username, password)
    items = fetch_tasks(access_token)

    cache = load_json_file(CACHE_FILE, {})
    if not isinstance(cache, dict):
        cache = {}

    now_dt = datetime.now(BAGHDAD_TZ)
    now_iso = now_dt.isoformat()
    cutoff_24h = now_dt - timedelta(hours=24)

    board_tasks: list[dict] = []
    batch_seen_ids: set[str] = set()

    for task in items:
        board_name = classify_board(task)
        if not board_name:
            continue

        raw_status = (((task.get("status") or {}).get("displayValue")) or "").strip().lower()
        stage = TARGET_STAGES.get(raw_status)
        if not stage:
            continue

        task_id = str((task.get("self") or {}).get("id") or task.get("taskCode") or "")
        if not task_id or task_id in batch_seen_ids:
            continue
        batch_seen_ids.add(task_id)

        prev_entry = cache.get(task_id) if isinstance(cache.get(task_id), dict) else None
        cached_desc = (prev_entry or {}).get("description", "-")

        if prev_entry is None or not cached_desc or cached_desc == "-":
            description = fetch_task_description(access_token, task_id, task)
        else:
            description = cached_desc

        if stage == "Done":
            dt_ref = parse_iso_dt(
                task.get("updatedOn")
                or task.get("modifiedOn")
                or task.get("completedOn")
                or task.get("startOn")
                or task.get("createdDate")
            ) or now_dt
            if dt_ref < cutoff_24h:
                continue

        card = build_board_card(task, stage, board_name, description, now_iso, prev_entry)
        board_tasks.append(card)

        cache[task_id] = {
            "stage": stage,
            "description": description,
            "stage_changed_at": card["stage_changed_at"],
            "last_seen_at": now_iso,
        }

    save_json_file(CACHE_FILE, cache)
    save_json_file(
        BOARD_DATA_FILE,
        {
            "generated_at": now_iso,
            "generated_display": now_dt.strftime("%d-%m-%Y %I:%M:%S %p"),
            "stages": ["New", "Assigned", "Accepted", "Processing", "Done"],
            "tasks": board_tasks,
        },
    )


if __name__ == "__main__":
    main()
