"""GitHub adapter for one configured project; tokens are never logged.

The App token reads the repository; the user PAT reads and changes the personal
Project. Each call has a fixed GitHub host, bounded response and no redirects.
The caller provides the tokens and must protect their storage and access.
"""
import hashlib
import json
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from mvp_decision import STATUSES, _date, _id
from mvp_errors import GitHubRequestError, read_failure
from request_counts import measure
from mvp_rate_limits import explicit_limit_message, header_integer, is_confirmed_rate_limit, rate_limits

API = "https://api.github.com"
MAX_RESPONSE = 8_000_000
MAX_PAGES = 1000
PROJECT_QUERY = """query($owner:String!,$number:Int!,$item:ID!){
 user(login:$owner){projectV2(number:$number){id}}
 node(id:$item){... on ProjectV2Item{id isArchived project{id
   statusField:field(name:"Status"){... on ProjectV2SingleSelectField{id name dataType options{id name}}}}
   status:fieldValueByName(name:"Status"){... on ProjectV2ItemFieldSingleSelectValue{name optionId field{... on ProjectV2SingleSelectField{id}}}}}}
}"""
PROJECT_ID_QUERY = "query($owner:String!,$number:Int!){user(login:$owner){projectV2(number:$number){id}}}"
PROJECT_BATCH_QUERY = """query($owner:String!,$number:Int!,$after:String){
 user(login:$owner){projectV2(number:$number){id
   statusField:field(name:"Status"){... on ProjectV2SingleSelectField{id name dataType options{id name}}}
   items(first:100,after:$after){nodes{id isArchived
     status:fieldValueByName(name:"Status"){... on ProjectV2ItemFieldSingleSelectValue{name optionId field{... on ProjectV2SingleSelectField{id}}}}}
     pageInfo{hasNextPage endCursor}}}}}
"""
STATUS_MUTATION = """mutation($project:ID!,$item:ID!,$field:ID!,$value:ProjectV2FieldValue!){
 updateProjectV2ItemFieldValue(input:{projectId:$project,itemId:$item,fieldId:$field,value:$value}){projectV2Item{id}}}
"""
ARCHIVED_QUERY = """query($owner:String!,$number:Int!,$after:String,$query:String!){
 user(login:$owner){projectV2(number:$number){id
  items(first:100,after:$after,archivedStates:[ARCHIVED],query:$query){nodes{id fullDatabaseId isArchived}
   pageInfo{hasNextPage endCursor}}}}}
"""
UNARCHIVE_MUTATION = """mutation($project:ID!,$item:ID!){
 unarchiveProjectV2Item(input:{projectId:$project,itemId:$item}){item{id}}}
"""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def request(path, token, *, body=None):
    """Perform one bounded request without retries or exposing failures."""
    if (not isinstance(path, str) or not path.startswith("/") or path.startswith("//")
            or not isinstance(token, str) or not token or re.search(r"[\s\x00-\x1f\x7f]", token)):
        raise ValueError("Invalid GitHub request")
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = Request(API + path, data=data, headers={"Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + token, "Content-Type": "application/json",
        "X-GitHub-Api-Version": "2026-03-10"}, method="GET" if data is None else "POST")
    resource = 'graphql' if path == '/graphql' else 'search' if path.startswith('/search/') else 'core'
    with measure(token, resource), rate_limits.attempt(token, resource):
        return _send(req, token, resource)


def _send(req, token, resource):
    try:
        with build_opener(_NoRedirect()).open(req, timeout=10) as response:
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise ValueError("GitHub response too large")
            if not raw and response.status in (201, 202, 204):
                return None, response.headers.get("Link")
            result = json.loads(raw)
            if resource == 'graphql' and isinstance(result, dict) and isinstance(result.get('errors'), list):
                if any(isinstance(item, dict) and item.get('type') == 'RATE_LIMITED' for item in result['errors']):
                    delay = rate_limits.response(token, resource, response.status, response.headers, rate_error=True)
                    raise GitHubRequestError('graphql-rate-limit', retry_seconds=delay)
            return result, response.headers.get("Link")
    except HTTPError as exc:
        code = exc.code
        delay = None
        if code in (403, 429):
            explicit = False
            if code == 403 and exc.fp is not None:
                try:
                    explicit = explicit_limit_message(exc.read(4096))
                except OSError:
                    pass
            delay = rate_limits.response(token, resource, code, exc.headers or {}, rate_error=explicit)
        if code in (401, 403, 404, 429):
            category = 'http-' + str(code)
        elif type(code) is int and 400 <= code < 500:
            category = 'http-4xx'
        elif type(code) is int and 500 <= code < 600:
            category = 'http-5xx'
            delay = header_integer(exc.headers or {}, 'Retry-After')
        else:
            category = 'http-other'
        raise GitHubRequestError(category, retry_seconds=delay) from None
    except URLError as exc:
        raise GitHubRequestError('timeout' if isinstance(exc.reason, TimeoutError) else 'network') from None
    except TimeoutError:
        raise GitHubRequestError('timeout') from None
    except OSError:
        raise GitHubRequestError('network') from None
    except (ValueError, UnicodeError):
        raise GitHubRequestError('invalid-data') from None


def closed_version(issue, item):
    """Match the same closed cycle and card across App and Project reads."""
    if (issue.get("state") != "closed" or not _node(item) or not _node(issue.get("node_id"))
            or not _id(issue.get("number")) or type(issue.get("comments")) is not int
            or issue["comments"] < 0 or "pull_request" in issue):
        return None
    dates = [issue.get(k) for k in ("created_at", "closed_at", "updated_at")]
    try:
        created, closed, updated = map(_date, dates)
    except (ValueError, TypeError):
        return None
    if not created <= closed <= updated:
        return None
    identity = [issue["number"], issue["node_id"], item, issue["comments"], *dates]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def _node(value):
    return isinstance(value, str) and 0 < len(value) <= 256 and re.fullmatch(r"[^\s\x00-\x1f\x7f]+", value)


class GitHub:
    def __init__(self, *, repository_id, owner, repository, project_owner, project_number,
                 app_token, project_token, transport=request, pr_flow_token=None):
        if (type(repository_id) is not int or repository_id <= 0
                or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", owner or "")
                or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", repository or "")
                or repository in (".", "..")
                or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", project_owner or "")
                or type(project_number) is not int or project_number <= 0
                or not callable(app_token) or not isinstance(project_token, str) or not callable(transport)
                or (pr_flow_token is not None and not callable(pr_flow_token))):
            raise ValueError("Invalid project configuration")
        self.repository_id, self.owner, self.repository = repository_id, owner, repository
        self.project_owner, self.project_number = project_owner, project_number
        self.app_token, self.project_token, self.transport = app_token, project_token, transport
        self.pr_flow_token = pr_flow_token
        self._last = None
        self._card_locator = None
        self._status_field = None
        self.scan_locators = {}
        self.closed_scan_nodes = set()

    def read_pr_candidates(self, issue_number):
        if self.pr_flow_token is None:
            raise ValueError("PR handoffs are not configured")
        from pr_flow_github import read_candidates
        return read_candidates(self, issue_number, token=self.pr_flow_token())

    def post_flow(self, issue_number, text):
        if (self.pr_flow_token is None or type(issue_number) is not int or issue_number <= 0
                or not isinstance(text, str) or not text.startswith("[FLOW]\nRola: automat\n")
                or len(text) > 1000):
            raise ValueError("Invalid PR handoff")
        from mvp_decision import parse_flow
        if parse_flow(text) not in ("review", "smoke"):
            raise ValueError("Invalid PR handoff")
        result, _ = self.transport(f"/repos/{self.owner}/{self.repository}/issues/{issue_number}/comments",
                                   self.pr_flow_token(), body={"body": text})
        if not isinstance(result, dict) or type(result.get("id")) is not int or result["id"] <= 0:
            raise ValueError("Unconfirmed handoff")

    def _graphql(self, query, variables):
        result, _ = self.transport("/graphql", self.project_token, body={"query": query, "variables": variables})
        if not isinstance(result, dict) or result.get("errors") or not isinstance(result.get("data"), dict):
            raise ValueError("Invalid GraphQL response")
        return result["data"]

    def _rest_pages(self, path, token, *, params=None):
        result = []
        for page in range(1, MAX_PAGES + 1):
            query = {**(params or {}), "per_page": 100, "page": page}
            rows, link = self.transport(path + "?" + urlencode(query), token)
            if not isinstance(rows, list) or len(rows) > 100:
                raise ValueError("Invalid GitHub page")
            result.extend(rows)
            if not link and len(rows) < 100:
                return result
            if link:
                if not isinstance(link, str):
                    raise ValueError("Invalid GitHub pagination")
                links = []
                for part in re.split(r",\s*(?=<)", link):
                    match = re.fullmatch(r'<([^>]+)>;\s*rel="([^"]+)"', part.strip())
                    if not match:
                        raise ValueError("Invalid GitHub pagination")
                    links.append(match.groups())
                next_links = [url for url, rel in links if rel == "next"]
                if not next_links:
                    return result
                if len(next_links) != 1:
                    raise ValueError("Invalid GitHub pagination")
                parsed = urlparse(next_links[0])
                pages = parse_qs(parsed.query).get("page", [])
                canonical = re.sub(r"^/repos/[^/]+/[^/]+/", f"/repositories/{self.repository_id}/", path)
                if (parsed.scheme != "https" or parsed.netloc != "api.github.com"
                        or parsed.path not in (path, canonical) or parsed.fragment
                        or pages != [str(page + 1)]):
                    raise ValueError("Invalid GitHub pagination")
        raise ValueError("GitHub page limit")

    def _project_items(self, *, status_field_id=None):
        path = f"/users/{self.project_owner}/projectsV2/{self.project_number}/items"
        items, cursor, seen = [], None, set()
        for _ in range(MAX_PAGES):
            params = {"per_page": 100}
            if status_field_id is not None:
                params["fields"] = status_field_id
            if cursor is not None:
                params["after"] = cursor
            page, link = self.transport(path + "?" + urlencode(params), self.project_token)
            if not isinstance(page, list) or len(page) > 100:
                raise ValueError("Invalid Project page")
            items.extend(page)
            links = []
            if link:
                if not isinstance(link, str):
                    raise ValueError("Invalid Project cursor")
                for part in re.split(r",\s*(?=<)", link):
                    match = re.fullmatch(r'<([^>]+)>;\s*rel="([^"]+)"', part.strip())
                    if not match:
                        raise ValueError("Invalid Project cursor")
                    links.append(match.groups())
            next_links = [url for url, rel in links if rel == "next"]
            if not next_links:
                return items
            if len(next_links) != 1:
                raise ValueError("Invalid Project cursor")
            parsed = urlparse(next_links[0])
            allowed_path = parsed.path == path or re.fullmatch(rf"/user/[0-9]+/projectsV2/{self.project_number}/items", parsed.path)
            values = parse_qs(parsed.query).get("after", [])
            if (parsed.scheme != "https" or parsed.netloc != "api.github.com" or not allowed_path
                    or parsed.fragment or len(values) != 1 or not values[0] or len(values[0]) > 2048
                    or values[0] in seen):
                raise ValueError("Invalid Project cursor")
            cursor = values[0]
            seen.add(cursor)
        raise ValueError("Project page limit")

    def _archived_item(self, number, issue_id):
        """Resolve a private archived item using Project search plus REST identity."""
        if type(number) is not int or number <= 0 or not _node(issue_id):
            raise ValueError("Invalid issue identity")
        after, seen, matches, project_id = None, set(), [], None
        for _ in range(MAX_PAGES):
            data = self._graphql(ARCHIVED_QUERY, {"owner": self.project_owner, "number": self.project_number,
                                                 "after": after, "query": "#" + str(number)})
            project = (data.get("user") or {}).get("projectV2") or {}
            if not _node(project.get("id")) or (project_id is not None and project_id != project["id"]):
                raise ValueError("Unknown Project")
            project_id = project["id"]
            page = project.get("items") or {}
            nodes, info = page.get("nodes"), page.get("pageInfo")
            if not isinstance(nodes, list) or not isinstance(info, dict):
                raise ValueError("Invalid archived Project page")
            for node in nodes:
                if (not isinstance(node, dict) or not _node(node.get("id")) or node.get("isArchived") is not True
                        or not isinstance(node.get("fullDatabaseId"), str)
                        or not re.fullmatch(r"[1-9][0-9]{0,19}", node["fullDatabaseId"])):
                    raise ValueError("Invalid archived Project item")
                path = f"/users/{self.project_owner}/projectsV2/{self.project_number}/items/{node['fullDatabaseId']}"
                item, _ = self.transport(path, self.project_token)
                if (not isinstance(item, dict) or item.get("node_id") != node["id"]
                        or item.get("archived_at") is None):
                    raise ValueError("Archived Project item changed")
                content = item.get("content") or {}
                if (item.get("content_type") == "Issue" and content.get("node_id") == issue_id
                        and content.get("number") == number
                        and str(content.get("repository_url", "")).casefold()
                            == (API + f"/repos/{self.owner}/{self.repository}").casefold()):
                    matches.append(item)
            if info.get("hasNextPage") is False:
                if len(matches) > 1:
                    raise ValueError("Ambiguous archived Project item")
                return matches[0] if matches else None
            after = info.get("endCursor")
            if info.get("hasNextPage") is not True or not isinstance(after, str) or not after or after in seen:
                raise ValueError("Invalid archived Project cursor")
            seen.add(after)
        raise ValueError("Archived Project page limit")

    def _batch_done_items(self):
        """Return only fully identified done cards; reject incomplete inventories."""
        cursor, seen, values, missing, project_id, field_spec = None, set(), {}, set(), None, None
        for _ in range(MAX_PAGES):
            data = self._graphql(PROJECT_BATCH_QUERY, {"owner": self.project_owner,
                                                       "number": self.project_number, "after": cursor})
            project = (data.get("user") or {}).get("projectV2") or {}
            field = project.get("statusField") or {}
            options = field.get("options")
            if (not _node(project.get("id")) or not _node(field.get("id"))
                    or field.get("name") != "Status" or field.get("dataType") != "SINGLE_SELECT"
                    or not isinstance(options, list)):
                raise ValueError("Invalid batch Project field")
            mapping = {option.get("name"): option.get("id") for option in options if isinstance(option, dict)}
            if (len(mapping) != len(options) or not STATUSES.issubset(mapping)
                    or any(not _node(value) for value in mapping.values())):
                raise ValueError("Invalid batch Project options")
            spec = (field["id"], tuple(sorted(mapping.items())))
            if project_id is not None and (project["id"] != project_id or spec != field_spec):
                raise ValueError("Batch Project changed")
            project_id, field_spec = project["id"], spec
            page = project.get("items") or {}
            nodes, info = page.get("nodes"), page.get("pageInfo")
            if not isinstance(nodes, list) or len(nodes) > 100 or not isinstance(info, dict):
                raise ValueError("Invalid batch Project page")
            for item in nodes:
                if (not isinstance(item, dict) or not _node(item.get("id")) or item["id"] in values
                        or type(item.get("isArchived")) is not bool):
                    raise ValueError("Invalid batch Project item")
                status = item.get("status")
                if status is not None and (not isinstance(status, dict) or status.get("name") not in mapping
                        or status.get("optionId") != mapping[status["name"]]
                        or (status.get("field") or {}).get("id") != field["id"]):
                    raise ValueError("Invalid batch Project status")
                values[item["id"]] = not item["isArchived"] and status is not None and status["name"] == "done"
                if not item["isArchived"] and status is None:
                    missing.add(item["id"])
            more, next_cursor = info.get("hasNextPage"), info.get("endCursor")
            if type(more) is not bool:
                raise ValueError("Invalid batch Project cursor")
            if not more:
                done = {key for key, present in values.items() if present}
                if missing:
                    numeric_field = self._project_status_field_id(field["id"])
                    observed = set()
                    for card in self._project_items(status_field_id=numeric_field):
                        if not isinstance(card, dict) or not _node(card.get("node_id")):
                            raise ValueError("Invalid REST Project item")
                        card_id = card["node_id"]
                        if card_id not in missing:
                            continue
                        if card_id in observed or "archived_at" not in card or card["archived_at"] is not None:
                            raise ValueError("Batch REST Project item changed")
                        observed.add(card_id)
                        if card.get("content_type") == "Issue" and self._rest_status(card, numeric_field, mapping) == "done":
                            done.add(card_id)
                return done
            if not _node(next_cursor) or next_cursor in seen:
                raise ValueError("Invalid batch Project cursor")
            cursor = next_cursor
            seen.add(cursor)
        raise ValueError("Batch Project page limit")

    def reconciliation_candidates(self, enrolled_at, known_issues=None, *, proofs=None):
        """Collect existing cards and issues created after enrollment, without writes."""
        boundary = _date(enrolled_at)
        if self.transport is request:
            # Every complete snapshot requires the personal Project. Check its
            # cooldown before spending installation requests on the same issue.
            rate_limits.check(self.project_token, 'core')
            rate_limits.check(self.project_token, 'graphql')
        token = self.app_token()
        repo_path = f"/repos/{self.owner}/{self.repository}"
        repo, _ = self.transport(repo_path, token)
        if (not isinstance(repo, dict) or repo.get("id") != self.repository_id
                or not isinstance(repo.get("full_name"), str)
                or repo["full_name"].casefold() != f"{self.owner}/{self.repository}".casefold()):
            raise ValueError("Repository identity changed")
        candidates, card_numbers, card_ids = set(), set(), set()
        items = self._project_items()
        historical = {}
        recent = {}
        locators = {}
        closed = set()
        for item in items:
            if (not isinstance(item, dict) or item.get("content_type") not in ("Issue", "PullRequest", "DraftIssue")
                    or "archived_at" not in item):
                raise ValueError("Invalid Project item")
            if item["content_type"] != "Issue" or item["archived_at"] is not None:
                continue
            content = item.get("content")
            if (not isinstance(content, dict) or not isinstance(content.get("repository_url"), str)
                    or type(content.get("number")) is not int or content["number"] <= 0):
                raise ValueError("Project issue identity unavailable")
            if content["repository_url"].casefold() == (API + repo_path).casefold():
                number = content["number"]
                if number in card_numbers:
                    raise ValueError("Ambiguous Project cards")
                if _node(item.get("node_id")):
                    if item["node_id"] in card_ids:
                        raise ValueError("Ambiguous Project card identity")
                    card_ids.add(item["node_id"])
                card_numbers.add(number)
                candidates.add(number)
                if (_node(content.get("node_id")) and _id(item.get("id"))
                        and _node(item.get("node_id")) and isinstance(item.get("project_url"), str)):
                    locators[number] = (content["node_id"], item["id"], item["node_id"], item["project_url"])
                    if content.get("state") == "closed":
                        closed.add(content["node_id"])
                if proofs and proofs.get(number) and closed_version(content, item.get("node_id")) == proofs[number]:
                    recent[number] = item["node_id"]
                if known_issues is not None and number not in known_issues and _node(item.get("node_id")):
                    try:
                        if (content.get("state") == "closed" and _node(content.get("node_id"))
                                and _date(content.get("created_at")) < boundary
                                and _date(content.get("updated_at")) < boundary
                                and _date(content.get("closed_at")) < boundary):
                            historical[number] = item["node_id"]
                    except (TypeError, ValueError):
                        pass  # Missing or unparseable evidence requires the full read.
        issues = self._rest_pages(repo_path + "/issues", token, params={"state": "all", "since": enrolled_at})
        for issue in issues:
            if not isinstance(issue, dict):
                raise ValueError("Invalid issue listing")
            if "pull_request" in issue:
                continue
            if type(issue.get("number")) is not int or issue["number"] <= 0:
                raise ValueError("Invalid issue listing")
            if _date(issue.get("created_at")) >= boundary:
                candidates.add(issue["number"])
        # A stale Project alone cannot suppress a lost event. Require the
        # independent repository listing and a fresh batch status as well.
        if recent:
            matches = {}
            for issue in issues:
                if "pull_request" in issue:
                    continue
                number = issue["number"]
                if number in recent:
                    matches[number] = (number not in matches and
                                       closed_version(issue, recent[number]) == proofs[number])
            recent = {n: item for n, item in recent.items() if matches.get(n)}
        # Also recover previously opened archived issues, including those last
        # updated before enrollment. Do not enqueue unrelated missing cards.
        open_issues = self._rest_pages(repo_path + "/issues", token, params={"state": "open"})
        for issue in open_issues:
            if not isinstance(issue, dict):
                raise ValueError("Invalid issue listing")
            if "pull_request" in issue:
                continue
            number = issue.get("number")
            if type(number) is not int or number <= 0:
                raise ValueError("Invalid issue listing")
            if number not in card_numbers and number not in candidates:
                if not _node(issue.get("node_id")):
                    raise ValueError("Issue identity unavailable")
                if self._archived_item(number, issue["node_id"]) is not None:
                    candidates.add(number)
            recent.pop(number, None)
        historical.update(recent)
        if historical:
            try:
                done_items = self._batch_done_items()
            except Exception as error:
                if is_confirmed_rate_limit(error):
                    raise  # Leave the scan pending without publishing a fallback list.
                failure = read_failure("done-batch", error)
                print(f"FLOW scan: full-read-fallback stage={failure['stage']} cause={failure['cause']}",
                      file=sys.stderr, flush=True)
                done_items = set()
            candidates.difference_update(number for number, item_id in historical.items() if item_id in done_items)
        # Publish only a complete inventory. Never transfer status or issue data.
        self.scan_locators = {n: locators[n] for n in candidates if n in locators}
        self.closed_scan_nodes = closed
        return sorted(candidates)


    def _project_status_field_id(self, field_id):
        # This client is scoped to one Project. The current GraphQL field
        # identity must match on every call. Never reuse values or options.
        key = (self.project_owner, self.project_number, field_id)
        now = time.monotonic()
        if self._status_field is not None:
            previous, numeric, until = self._status_field
            if previous == key and now < until:
                return numeric
        self._status_field = None
        path = f"/users/{self.project_owner}/projectsV2/{self.project_number}/fields"
        fields, link = self.transport(path + "?per_page=100", self.project_token)
        if not isinstance(fields, list) or len(fields) > 100 or link:
            raise ValueError("Incomplete REST Project fields")
        matches = [row for row in fields if isinstance(row, dict) and row.get("name") == "Status"]
        if (len(matches) != 1 or matches[0].get("node_id") != field_id
                or matches[0].get("data_type") != "single_select" or not _id(matches[0].get("id"))):
            raise ValueError("Invalid REST Project field")
        self._status_field = (key, matches[0]["id"], now + 300)
        return matches[0]["id"]

    @staticmethod
    def _rest_status(card, field_id, options):
        fields = card.get("fields")
        if (not isinstance(fields, list) or len(fields) != 1 or not isinstance(fields[0], dict)
                or fields[0].get("id") != field_id or fields[0].get("name") != "Status"
                or fields[0].get("data_type") != "single_select" or "value" not in fields[0]):
            raise ValueError("Invalid REST Project status field")
        value = fields[0]["value"]
        if value is None:
            return None
        name = value.get("name") if isinstance(value, dict) else None
        raw = name.get("raw") if isinstance(name, dict) else None
        if not isinstance(raw, str) or raw not in options or value.get("id") != options[raw]:
            raise ValueError("Invalid REST Project option")
        return raw

    def _read_project_card(self, card, issue_id):
        item_id = card.get("node_id")
        if not _node(item_id) or "archived_at" not in card:
            raise ValueError("Invalid Project card")
        variables = {"owner": self.project_owner, "number": self.project_number, "item": item_id}
        data = self._graphql(PROJECT_QUERY, variables)
        project = (data.get("user") or {}).get("projectV2") or {}
        item = data.get("node") or {}
        field = (item.get("project") or {}).get("statusField") or {}
        value = item.get("status")
        options = field.get("options")
        archived = card["archived_at"] is not None
        if (not _node(project.get("id")) or item.get("id") != item_id or item.get("isArchived") is not archived
                or (item.get("project") or {}).get("id") != project["id"] or not _node(field.get("id"))
                or field.get("name") != "Status" or field.get("dataType") != "SINGLE_SELECT"
                or not isinstance(options, list) or "status" not in item):
            raise ValueError("Invalid Project field")
        mapping = {option.get("name"): option.get("id") for option in options if isinstance(option, dict)}
        if (len(mapping) != len(options) or not STATUSES.issubset(mapping)
                or any(not _node(x) for x in mapping.values())
                or len(set(mapping.values())) != len(mapping)
                or (value is not None and (not isinstance(value, dict) or value.get("name") not in mapping
                    or value.get("optionId") != mapping[value["name"]]
                    or (value.get("field") or {}).get("id") != field["id"]))):
            raise ValueError("Invalid Project status")
        status = value["name"] if value is not None else None
        if value is None and not archived:
            # GitHub can omit the GraphQL value for a private issue even when
            # this same Project token can see it through the field-specific REST API.
            if not _id(card.get("id")) or not isinstance(card.get("project_url"), str):
                raise ValueError("Invalid REST Project card identity")
            numeric_field = self._project_status_field_id(field["id"])
            path = f"/users/{self.project_owner}/projectsV2/{self.project_number}/items/{card['id']}"
            observed, _ = self.transport(path + "?" + urlencode({"fields": numeric_field}), self.project_token)
            if (not isinstance(observed, dict) or observed.get("id") != card["id"]
                    or observed.get("node_id") != item_id or observed.get("project_url") != card["project_url"]
                    or observed.get("content_type") != "Issue"
                    or (observed.get("content") or {}).get("node_id") != issue_id
                    or "archived_at" not in observed or observed["archived_at"] is not None):
                raise ValueError("REST Project card changed")
            status = self._rest_status(observed, numeric_field, mapping)
        return project["id"], field["id"], mapping, status

    def active_project_status(self, issue_id):
        """Read the status of exactly one active Project card for a known issue."""
        if not _node(issue_id):
            raise ValueError("Invalid issue identity")
        matches = [item for item in self._project_items() if item.get("content_type") == "Issue"
                   and (item.get("content") or {}).get("node_id") == issue_id]
        if len(matches) != 1 or "archived_at" not in matches[0] or matches[0]["archived_at"] is not None:
            raise ValueError("Project card unavailable")
        return self._read_project_card(matches[0], issue_id)[3]


    def _find_card(self, issue_number, issue_id):
        # Keep a locator for the last complete read, never a cached card or status.
        locator, self._card_locator = self._card_locator, None
        hint = self.scan_locators.pop(issue_number, None)
        if locator is None or locator[0] != issue_id:
            locator = hint
        if locator is not None and locator[0] == issue_id:
            _, numeric_id, node_id, project_url = locator
            path = f"/users/{self.project_owner}/projectsV2/{self.project_number}/items/{numeric_id}"
            try:
                card, _ = self.transport(path, self.project_token)
            except GitHubRequestError as exc:
                if exc.category != "http-404":
                    raise
            else:
                if isinstance(card, dict) and isinstance(card.get("content"), dict):
                    content = card["content"]
                    repo_url = content.get("repository_url")
                    if (_id(card.get("id")) and card["id"] == numeric_id and card.get("node_id") == node_id
                            and card.get("project_url") == project_url and card.get("content_type") == "Issue"
                            and "archived_at" in card and card["archived_at"] is None
                            and content.get("node_id") == issue_id and type(content.get("number")) is int
                            and content["number"] == issue_number
                            and isinstance(repo_url, str)
                            and repo_url.casefold() == (API + f"/repos/{self.owner}/{self.repository}").casefold()):
                        return card

        matches = []
        for item in self._project_items():
            if (not isinstance(item, dict) or not _node(item.get("node_id"))
                    or item.get("content_type") not in ("Issue", "PullRequest", "DraftIssue")
                    or "archived_at" not in item):
                raise ValueError("Invalid Project item")
            content = item.get("content")
            if item["content_type"] == "Issue" and (not isinstance(content, dict) or not _node(content.get("node_id"))):
                raise ValueError("Project issue identity unavailable")
            if item["content_type"] == "Issue" and content["node_id"] == issue_id:
                if item["archived_at"] is not None:
                    raise ValueError("Project card is archived")
                matches.append(item)
        if len(matches) > 1:
            raise ValueError("Ambiguous Project card")
        if not matches:
            archived = self._archived_item(issue_number, issue_id)
            if archived is not None:
                matches.append(archived)
        return matches[0] if matches else None

    def read_background(self, repository_id, issue_number):
        """A fresh REST card can supply the opening header for a closed issue."""
        hint = self.scan_locators.get(issue_number)
        if repository_id == self.repository_id and hint and hint[0] in self.closed_scan_nodes:
            if self.transport is request:
                rate_limits.check(self.project_token, "core")
                rate_limits.check(self.project_token, "graphql")
            card = self._find_card(issue_number, hint[0])
            content = (card or {}).get("content") or {}
            if (content.get("state") == "closed" and content.get("node_id") == hint[0]
                    and card.get("archived_at") is None and card.get("node_id") == hint[2]
                    and content.get("created_at") and content.get("updated_at")
                    and content.get("closed_at") and "pull_request" not in content):
                return self._read_snapshot(repository_id, issue_number, card)
        return self.read(repository_id, issue_number)

    def read(self, repository_id, issue_number):
        return self._read_snapshot(repository_id, issue_number, None)

    def _read_snapshot(self, repository_id, issue_number, opening_card):
        self._last = None
        if repository_id != self.repository_id or type(issue_number) is not int or issue_number <= 0:
            raise ValueError("Unknown issue")
        if self.transport is request:
            # Every complete snapshot requires the personal Project. Check its
            # cooldown before spending installation requests on the same issue.
            rate_limits.check(self.project_token, 'core')
            rate_limits.check(self.project_token, 'graphql')
        token = self.app_token()
        repo_path = f"/repos/{self.owner}/{self.repository}"
        repo, _ = self.transport(repo_path, token)
        if (not isinstance(repo, dict) or repo.get("id") != self.repository_id
                or not isinstance(repo.get("full_name"), str)
                or repo["full_name"].casefold() != f"{self.owner}/{self.repository}".casefold()):
            raise ValueError("Repository identity changed")
        path = f"/repos/{self.owner}/{self.repository}/issues/{issue_number}"
        issue = opening_card["content"] if opening_card else self.transport(path, token)[0]
        if (not isinstance(issue, dict) or issue.get("number") != issue_number or not _node(issue.get("node_id"))
                or issue.get("state") not in ("open", "closed") or "pull_request" in issue):
            raise ValueError("Invalid issue")
        comments = self._rest_pages(path + "/comments", token)
        events = self._rest_pages(path + "/events", token)
        records = []
        for item in comments:
            user = item.get("user") if isinstance(item, dict) else None
            if not isinstance(user, dict):
                raise ValueError("Invalid comment author")
            records.append({"id": item.get("id"), "author_id": user.get("id"),
                            "body": item.get("body"), "created_at": item.get("created_at"),
                            "updated_at": item.get("updated_at")})
        reopens = [{"id": event.get("id"), "created_at": event.get("created_at")}
                   for event in events if isinstance(event, dict) and event.get("event") == "reopened"]
        if any(not isinstance(item["created_at"], str) or type(item["id"]) is not int for item in reopens):
            raise ValueError("Invalid reopen event")
        reopens.sort(key=lambda item: (item["created_at"], item["id"]))
        card = opening_card or self._find_card(issue_number, issue["node_id"])
        variables = {"owner": self.project_owner, "number": self.project_number}
        if card is None:
            data = self._graphql(PROJECT_ID_QUERY, variables)
            project = (data.get("user") or {}).get("projectV2") or {}
            if not _node(project.get("id")):
                raise ValueError("Unknown Project")
            return {"complete": True, "missing_card": True, "state": issue["state"].upper(),
                    "created_at": issue.get("created_at"), "updated_at": issue.get("updated_at")}
        item_id = card.get("node_id")
        if not _node(item_id):
            raise ValueError("Invalid Project card")
        project_id, field_id, mapping, status = self._read_project_card(card, issue["node_id"])
        archived = card["archived_at"] is not None
        # Re-read the issue header after collecting the snapshot. The worker also reads
        # the complete snapshot twice before it attempts a status change.
        again, _ = self.transport(path, token)
        if opening_card and (again.get("closed_at") != issue["closed_at"]
                             or again.get("number") != issue_number or "pull_request" in again
                             or any(issue.get(k) != again.get(k) for k in ("node_id", "state", "created_at", "updated_at"))):
            return self.read(repository_id, issue_number)
        if any(issue.get(key) != again.get(key) for key in ("node_id", "state", "created_at", "updated_at")):
            raise ValueError("Issue changed during read")
        numeric_id = card.get("id")
        project_url = card.get("project_url")
        if not archived and _id(numeric_id) and isinstance(project_url, str):
            self._card_locator = (issue["node_id"], numeric_id, item_id, project_url)
        self._last = {"repo": repository_id, "number": issue_number, "project": project_id, "item": item_id,
                      "field": field_id, "options": mapping, "missing": False, "archived": archived,
                      "state": issue["state"]}
        return {"complete": True, "state": issue["state"].upper(), "status": status,
                "created_at": issue.get("created_at"), "updated_at": issue.get("updated_at"),
                "comments": records, "latest_reopen": reopens[-1] if reopens else None,
                "project_id": project_id, "item_id": item_id, "archived_card": archived,
                "scan_version": closed_version(again, item_id) if status == "done" and not archived else None}

    def unarchive(self, repository_id, issue_number):
        last = self._last
        self._last = None
        if (not isinstance(last, dict) or last.get("repo") != repository_id or last.get("number") != issue_number
                or last.get("archived") is not True or last.get("state") != "open"):
            raise ValueError("Unverified archived Project item")
        data = self._graphql(UNARCHIVE_MUTATION, {"project": last["project"], "item": last["item"]})
        if ((data.get("unarchiveProjectV2Item") or {}).get("item") or {}).get("id") != last["item"]:
            raise ValueError("Invalid unarchive response")

    def set_status(self, repository_id, issue_number, status):
        last = self._last
        if (not last or last.get("missing") or last.get("archived") or last["repo"] != repository_id or last["number"] != issue_number
                or status not in STATUSES):
            raise ValueError("Unverified write target")
        result = self._graphql(STATUS_MUTATION, {"project": last["project"], "item": last["item"],
            "field": last["field"], "value": {"singleSelectOptionId": last["options"][status]}})
        if ((result.get("updateProjectV2ItemFieldValue") or {}).get("projectV2Item") or {}).get("id") != last["item"]:
            raise ValueError("Unconfirmed Project write")
        self._last = None
