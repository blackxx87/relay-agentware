"""Read a public GitHub release and map its publication day to a planned milestone."""

from datetime import date, datetime, timezone, timedelta
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from relay.board import digest
from relay.policy import is_int, valid_name

RECORD = Path(__file__).resolve().parents[1] / "examples" / "flask-release.json"
FIELDS = ("id", "tag_name", "published_at", "html_url", "draft", "prerelease")
PATH_SEGMENT = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}")
RESPONSE_LIMIT = 262_144


class StayOnReleaseEndpoint(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, "Release endpoint redirected", headers, fp)


def release_url(owner, repo, tag):
    if not all(isinstance(segment, str) and PATH_SEGMENT.fullmatch(segment)
               for segment in (owner, repo, tag)):
        raise ValueError("Use a repository owner, name and tag with simple GitHub identifiers")
    return f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{tag}"


def fetch_release(mapping):
    address = release_url(mapping["owner"], mapping["repository"], mapping["tag"])
    request = Request(address, headers={
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2026-03-10",
        "User-Agent": "Relay-Release-Adapter",
    })
    with build_opener(StayOnReleaseEndpoint()).open(request, timeout=8) as response:
        raw = response.read(RESPONSE_LIMIT + 1)
    if len(raw) > RESPONSE_LIMIT:
        raise ValueError("Release response exceeds the input limit")
    return json.loads(raw)


def map_release(raw, mapping):
    if not isinstance(raw, dict) or not set(FIELDS) <= raw.keys():
        raise ValueError("Release response lacks the required public fields")
    record = {name: raw[name] for name in FIELDS}
    release_url(mapping["owner"], mapping["repository"], mapping["tag"])
    expected_url = (
        "https://github.com/" + mapping["owner"] + "/" + mapping["repository"]
        + "/releases/tag/" + mapping["tag"]
    )
    if (not is_int(record["id"], 1, 2**63-1)
            or record["tag_name"] != mapping["tag"] or record["html_url"] != expected_url
            or record["draft"] is not False or record["prerelease"] is not False):
        raise ValueError("Expected a final public release for the configured repo and tag")
    timestamp = record["published_at"]
    if not isinstance(timestamp, str) or not timestamp.endswith("Z"):
        raise ValueError("Release must specify an explicit UTC publication timestamp")
    published = datetime.fromisoformat(timestamp[:-1] + "+00:00")
    if published.utcoffset() != timedelta(0) or mapping["timezone"] != "UTC":
        raise ValueError("This release adapter supports calendar-day slots in UTC")
    first_day = date.fromisoformat(mapping["day_one"])
    slot = (published.astimezone(timezone.utc).date() - first_day).days + 1
    if not is_int(slot, 1, 365) or not is_int(mapping["source_version"], 1, 1_000_000):
        raise ValueError("Release is outside the plan calendar or has an invalid local version")
    if not valid_name(mapping["target"]):
        raise ValueError("Invalid local milestone identifier")

    reference = "github/" + mapping["owner"] + "/" + mapping["repository"] + "/" + str(record["id"])
    if not valid_name(reference):
        raise ValueError("Release identity exceeds the local reference limit")
    fingerprint = digest(record)
    # Separate the provider identity and the digest from Relay's ordered versions.
    return {
        "event": reference, "reference": reference,
        "kind": "dependency", "target": mapping["target"], "value": slot,
        "version": mapping["source_version"],
        "note": "Published at " + timestamp + " · public fields SHA-256 " + fingerprint,
    }, {"record": record, "sha256": fingerprint, "mapped_slot": slot, "timezone": "UTC"}


def archived_release(path=RECORD):
    stored = json.loads(Path(path).read_text(encoding="utf-8"))
    event, evidence = map_release(stored["record"], stored["mapping"])
    if evidence["sha256"] != stored["fields_sha256"]:
        raise ValueError("The archived release differs from its recorded fingerprint")
    return stored["mapping"], event, evidence
