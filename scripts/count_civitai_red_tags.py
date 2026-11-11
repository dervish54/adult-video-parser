"""Count weekly XXX videos for Civitai Red's finite tag indexes and bot candidates."""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
import time
from datetime import datetime, time as day_time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bot.config import REQUEST_TIMEOUT  # noqa: E402
from parsers.civitai_red import (  # noqa: E402
    API_URL,
    CivitaiRedParser,
    TAG_SEEDS,
    has_browsing_level,
    parse_tag_payload,
)

EVIDENCE_DIR = ROOT / "data"
JSON_PATH = EVIDENCE_DIR / "civitai_red_tag_counts.json"
CSV_PATH = ROOT / "data/civitai_red_tag_counts.csv"
TAG_URL = "https://civitai.red/api/trpc/tag.getAll"
PAGE_SIZE = 200
TAG_PAGE_SIZE = 200
MAX_TAG_PAGES = 100
MAX_VIDEO_PAGES = 500
XXX_BROWSING_LEVEL = 16
COUNT_PRIORITY_NAMES = ("nude", "nudity", "cum", "man", "pov")
COUNT_PRIORITY = {name: index for index, name in enumerate(COUNT_PRIORITY_NAMES)}
LOCAL_TIMEZONE = ZoneInfo("Europe/Moscow")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
except (AttributeError, OSError):
    pass


def as_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo("UTC"))
    return parsed.astimezone(LOCAL_TIMEZONE)


async def request_with_retry(parser, client, method: str, url: str, **kwargs):
    last_error = None
    for retry in range(3):
        try:
            return await parser._request_json(client, method, url, **kwargs)
        except Exception as exc:  # parser retries transient HTTP errors internally
            last_error = exc
            if retry < 2:
                await asyncio.sleep(3 * (retry + 1))
    raise last_error


def candidate_sort_key(record: dict) -> tuple:
    name = str(record.get("name") or "").casefold()
    return COUNT_PRIORITY.get(name, len(COUNT_PRIORITY)), name, record.get("id", 0)


async def discover_countable_tags(parser, client) -> tuple[list[dict], dict]:
    tags: dict[int, dict] = {}
    category_ids: set[int] = set()
    blank_name_ids: set[int] = set()
    ids_by_name: dict[str, set[int]] = {}
    type_pages: dict[str, int] = {}
    seed_pages_read = 0
    moderation_seed_pages_read = 0

    def add_tag(row: dict, scope: str) -> None:
        tag_id = row.get("id")
        if not isinstance(tag_id, int):
            return
        if row.get("isCategory") is True:
            category_ids.add(tag_id)
            return
        name = row.get("name")
        if not isinstance(name, str) or not name.strip():
            blank_name_ids.add(tag_id)
            return
        name = name.strip()
        record = tags.setdefault(tag_id, {"id": tag_id, "name": name, "scopes": []})
        if scope not in record["scopes"]:
            record["scopes"].append(scope)
        ids_by_name.setdefault(name.casefold(), set()).add(tag_id)

    # Label has a paginated inventory. Moderation and UserGenerated results
    # are query-indexed, so collect bounded seed results and mark the scope partial.
    for tag_type in ("Label", "Moderation"):
        seen_page_fingerprints: set[tuple] = set()
        for page in range(1, MAX_TAG_PAGES + 1):
            payload = {"json": {
                "query": "",
                "limit": TAG_PAGE_SIZE,
                "types": [tag_type],
                "nsfw": True,
                "page": page,
            }}
            body = await request_with_retry(parser, client, "POST", TAG_URL, json=payload)
            rows = parse_tag_payload(body)
            fingerprint = tuple(row.get("id") for row in rows)
            if fingerprint in seen_page_fingerprints:
                raise RuntimeError(f"repeated {tag_type} tag catalog page {page}")
            seen_page_fingerprints.add(fingerprint)
            type_pages[tag_type] = page
            for row in rows:
                add_tag(row, tag_type)
            if len(rows) < TAG_PAGE_SIZE:
                break
        else:
            raise RuntimeError(f"{tag_type} tag catalog did not reach its final page")

    for seed in TAG_SEEDS:
        payload = {"json": {
            "query": seed,
            "limit": TAG_PAGE_SIZE,
            "types": [],
            "nsfw": True,
            "page": 1,
        }}
        body = await request_with_retry(parser, client, "POST", TAG_URL, json=payload)
        rows = parse_tag_payload(body)
        seed_pages_read += 1
        for row in rows:
            add_tag(row, "bot_seed_results")

    for seed in TAG_SEEDS:
        payload = {"json": {
            "query": seed,
            "limit": TAG_PAGE_SIZE,
            "types": ["Moderation"],
            "nsfw": True,
            "page": 1,
        }}
        body = await request_with_retry(parser, client, "POST", TAG_URL, json=payload)
        rows = parse_tag_payload(body)
        moderation_seed_pages_read += 1
        for row in rows:
            add_tag(row, "Moderation_seed_results")

    result = sorted(tags.values(), key=candidate_sort_key)
    return result, {
        "type_filter": "all Label pages, plus one page per default and Moderation one-letter seed query",
        "enumerated_types": ["Label", "Moderation"],
        "type_pages_read": type_pages,
        "query_seeds": TAG_SEEDS,
        "seed_query_pages_read": seed_pages_read,
        "moderation_seed_query_pages_read": moderation_seed_pages_read,
        "included_condition": "isCategory=false; non-empty name; enumerated type records or bot seed results",
        "excluded_category_count": len(category_ids),
        "excluded_blank_name_count": len(blank_name_ids),
        "page_size": TAG_PAGE_SIZE,
        "distinct_candidate_ids": len(result),
        "distinct_candidate_names": len(ids_by_name),
        "names_with_multiple_ids": sum(len(ids) > 1 for ids in ids_by_name.values()),
        "complete": (
            seed_pages_read == len(TAG_SEEDS)
            and moderation_seed_pages_read == len(TAG_SEEDS)
            and set(type_pages) == {"Label", "Moderation"}
        ),
        "site_wide_complete": False,
        "coverage_limit": "UserGenerated tags beyond the bot's one-page-per-seed results and Moderation tags beyond one page per one-letter seed are not fully enumerated; System tags are excluded from the video tag inventory.",
    }


async def count_videos_for_tag(
    parser,
    client,
    tag_id: int,
    start_local: datetime,
    end_local: datetime,
) -> dict:
    cursor = ""
    seen_cursors: set[str] = set()
    seen_ids: set[int] = set()
    window_ids: set[int] = set()
    pages = 0
    anomalies: list[str] = []
    outside_window = 0
    excluded_non_xxx_items = 0
    complete = False
    stop_reason = None
    newest_seen = None
    oldest_seen = None

    for _ in range(MAX_VIDEO_PAGES):
        params = {
            "type": "video",
            "sort": "Newest",
            "period": "Week",
            "limit": PAGE_SIZE,
            "browsingLevel": XXX_BROWSING_LEVEL,
            "tags": tag_id,
        }
        if cursor:
            params["cursor"] = cursor
        body = await request_with_retry(parser, client, "GET", API_URL, params=params)
        items = body.get("items", []) or []
        pages += 1
        timestamps = []

        for item in items:
            if not isinstance(item, dict):
                anomalies.append("non_object_item")
                continue
            if item.get("type") != "video":
                anomalies.append("non_video_result")
                continue
            video_id = item.get("id")
            created_at = as_datetime(item.get("createdAt"))
            if not isinstance(video_id, int) or created_at is None:
                anomalies.append("missing_id_or_created_at")
                continue

            timestamps.append(created_at)
            level = item.get("browsingLevel")
            if not isinstance(level, int) or isinstance(level, bool):
                anomalies.append("missing_browsing_level")
                continue
            if not has_browsing_level(item, XXX_BROWSING_LEVEL):
                excluded_non_xxx_items += 1
                continue
            if video_id in seen_ids:
                continue
            seen_ids.add(video_id)
            if start_local <= created_at < end_local:
                window_ids.add(video_id)
                if newest_seen is None or created_at > newest_seen:
                    newest_seen = created_at
                if oldest_seen is None or created_at < oldest_seen:
                    oldest_seen = created_at
            else:
                outside_window += 1

        if not timestamps and items:
            anomalies.append("page_without_parseable_timestamps")

        next_cursor = str((body.get("metadata") or {}).get("nextCursor") or "")
        if not next_cursor:
            if len(items) >= PAGE_SIZE:
                anomalies.append("full_page_without_cursor")
            else:
                complete = True
                stop_reason = "api_end"
            break
        if next_cursor in seen_cursors:
            anomalies.append("repeated_cursor")
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor
    else:
        anomalies.append("video_page_limit_reached")

    return {
        "tag_id": tag_id,
        "count": len(window_ids),
        "pages_read": pages,
        "unique_ids_scanned": len(seen_ids),
        "newest_in_window_local": newest_seen.isoformat() if newest_seen else None,
        "oldest_in_window_local": oldest_seen.isoformat() if oldest_seen else None,
        "outside_window_items_returned": outside_window,
        "excluded_non_xxx_items": excluded_non_xxx_items,
        "complete": complete and not anomalies,
        "stop_reason": stop_reason,
        "anomalies": sorted(set(anomalies)),
    }


def save_checkpoint(evidence: dict) -> None:
    temporary_path = JSON_PATH.with_suffix(".json.tmp")
    temporary_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for attempt in range(8):
        try:
            temporary_path.replace(JSON_PATH)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(0.2 * (attempt + 1))


def write_csv_if_complete(evidence: dict) -> bool:
    tags = evidence.get("tags") or []
    if not evidence.get("all_tag_counts_complete") or not tags:
        return False

    duplicate_names: dict[str, int] = {}
    for tag in tags:
        key = tag["name"].casefold()
        duplicate_names[key] = duplicate_names.get(key, 0) + 1

    ranked = sorted(tags, key=lambda row: (-row["count"], row["name"].casefold(), row["id"]))
    with CSV_PATH.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Тег", "Кол-во объектов"])
        for row in ranked:
            name = row["name"]
            if duplicate_names[name.casefold()] > 1:
                name = f"{name} [ID {row['id']}]"
            writer.writerow((name, row["count"]))
    return True


async def main(max_tags: int | None = None, discover_only: bool = False) -> None:
    now = datetime.now(LOCAL_TIMEZONE)
    first_date = now.date() - timedelta(days=6)
    start_local = datetime.combine(first_date, day_time.min, tzinfo=LOCAL_TIMEZONE)
    end_local = datetime.combine(now.date() + timedelta(days=1), day_time.min, tzinfo=LOCAL_TIMEZONE)
    parser = CivitaiRedParser(timeout=REQUEST_TIMEOUT)

    if JSON_PATH.exists():
        try:
            evidence = json.loads(JSON_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            evidence = {}
    else:
        evidence = {}

    same_window = (
        evidence.get("window_start_inclusive_local") == start_local.isoformat()
        and evidence.get("window_end_exclusive_local") == end_local.isoformat()
    )
    if not same_window:
        evidence = {}

    evidence.setdefault("source", "civitai.red")
    evidence.setdefault("started_at_local", now.isoformat())
    evidence["last_resumed_at_local"] = now.isoformat()
    evidence["completed_at_local"] = None
    evidence["window_start_inclusive_local"] = start_local.isoformat()
    evidence["window_end_exclusive_local"] = end_local.isoformat()
    evidence["query"] = {
        "type": "video",
        "sort": "Newest",
        "period": "Week",
        "browsingLevel": XXX_BROWSING_LEVEL,
        "date_filter": "client-side createdAt in the seven latest Moscow calendar dates; Week is a server-side candidate filter",
        "one_tag_id_per_request": True,
    }
    evidence.setdefault("tags", [])

    async with parser._client() as client:
        saved_candidates = evidence.get("candidate_tags")
        saved_taxonomy = evidence.get("taxonomy")
        if (
            not discover_only
            and isinstance(saved_candidates, list)
            and isinstance(saved_taxonomy, dict)
            and saved_taxonomy.get("complete") is True
        ):
            tags, taxonomy = saved_candidates, saved_taxonomy
        else:
            tags, taxonomy = await discover_countable_tags(parser, client)
        tags = sorted(tags, key=candidate_sort_key)
        evidence["taxonomy"] = taxonomy
        print(json.dumps({"candidate_discovery_complete_for_scope": taxonomy["complete"], "countable_tags": len(tags), "type_pages": taxonomy["type_pages_read"], "seed_queries": taxonomy["seed_query_pages_read"], "moderation_seed_queries": taxonomy["moderation_seed_query_pages_read"], "site_wide_complete": taxonomy["site_wide_complete"], "already_counted": sum(bool(row.get("complete")) for row in evidence["tags"])}, ensure_ascii=False), flush=True)
        if discover_only:
            evidence["taxonomy"] = taxonomy
            evidence["candidate_tags"] = tags
            evidence["full_tag_count"] = len(tags)
            evidence["collection_scope"] = taxonomy["type_filter"]
            save_checkpoint(evidence)
            return

        evidence["candidate_tags"] = tags
        selected_tags = tags[:max_tags] if max_tags is not None else tags
        selected_ids = {tag["id"] for tag in selected_tags}
        existing = {
            int(row["id"]): row
            for row in evidence["tags"]
            if isinstance(row, dict)
            and isinstance(row.get("id"), int)
            and row.get("complete") is True
            and row["id"] in selected_ids
        }
        evidence["requested_tag_count"] = len(selected_tags)
        evidence["full_tag_count"] = len(tags)
        evidence["collection_scope"] = taxonomy["type_filter"]

        refreshed = []
        total = len(selected_tags)
        for index, tag in enumerate(selected_tags, 1):
            result = existing.get(tag["id"])
            if result is None:
                result = await count_videos_for_tag(parser, client, tag["id"], start_local, end_local)
                result["counted_at_local"] = datetime.now(LOCAL_TIMEZONE).isoformat()
            result = dict(result)
            result["id"] = tag["id"]
            result["name"] = tag["name"]
            result["scopes"] = tag.get("scopes", [])
            refreshed.append(result)
            if index % 25 == 0 or index == total:
                refreshed_ids = {item["id"] for item in refreshed}
                evidence["tags"] = refreshed + [row for row in evidence["tags"] if row.get("id") in selected_ids - refreshed_ids]
                evidence["completed_tags"] = sum(row.get("complete") is True for row in evidence["tags"])
                evidence["all_tag_counts_complete"] = (
                    taxonomy["complete"]
                    and max_tags is None
                    and len(refreshed) == len(tags)
                    and all(row.get("complete") is True for row in refreshed)
                )
                save_checkpoint(evidence)
            if index == 1 or index % 10 == 0 or index == total:
                print(json.dumps({"progress": f"{index}/{total}", "tag": tag["name"], "id": tag["id"], "count": result["count"], "complete": result["complete"], "pages": result["pages_read"], "anomalies": result["anomalies"]}, ensure_ascii=False), flush=True)

    refreshed_ids = {item["id"] for item in refreshed}
    evidence["tags"] = refreshed + [row for row in evidence["tags"] if row.get("id") in selected_ids - refreshed_ids]
    evidence["completed_at_local"] = datetime.now(LOCAL_TIMEZONE).isoformat()
    evidence["all_tag_counts_complete"] = (
        evidence["taxonomy"]["complete"]
        and max_tags is None
        and len(refreshed) == len(tags)
        and all(row.get("complete") is True for row in refreshed)
    )
    evidence["completed_tags"] = sum(row.get("complete") is True for row in evidence["tags"])
    evidence["excluded_outside_calendar_candidates"] = sum(row.get("outside_window_items_returned", 0) for row in refreshed)
    save_checkpoint(evidence)

    if write_csv_if_complete(evidence):
        ranked = sorted(evidence["tags"], key=lambda row: (-row["count"], row["name"].casefold(), row["id"]))
        print(json.dumps({"csv_written": str(CSV_PATH), "rows": len(ranked), "top": ranked[:10]}, ensure_ascii=False), flush=True)
    else:
        print(json.dumps({"csv_written": False, "complete": evidence["all_tag_counts_complete"], "completed_tags": evidence["completed_tags"], "requested_tag_count": evidence["requested_tag_count"], "reason": "scoped candidate inventory or requested counts are incomplete; no CSV written"}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser_args = argparse.ArgumentParser()
    parser_args.add_argument("--max-tags", type=int, default=None, help="Count only the first N taxonomy tags for a calibration run")
    parser_args.add_argument("--discover-only", action="store_true", help="Enumerate finite tag types and bot seed candidates without counting videos")
    args = parser_args.parse_args()
    asyncio.run(main(args.max_tags, args.discover_only))
