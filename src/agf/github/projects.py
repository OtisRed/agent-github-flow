"""Read the paginated Project inventory without publishing partial results."""

import re

from agf.issues.decision import STATUSES


MAX_PAGES = 1000
PROJECT_BATCH_QUERY = """query($owner:String!,$number:Int!,$after:String){
 user(login:$owner){projectV2(number:$number){id
   statusField:field(name:"Status"){... on ProjectV2SingleSelectField{id name dataType options{id name}}}
   items(first:100,after:$after){nodes{id isArchived
     status:fieldValueByName(name:"Status"){... on ProjectV2ItemFieldSingleSelectValue{name optionId field{... on ProjectV2SingleSelectField{id}}}}}
     pageInfo{hasNextPage endCursor}}}}}
"""


def _node(value):
    return isinstance(value, str) and 0 < len(value) <= 256 and re.fullmatch(r"[^\s\x00-\x1f\x7f]+", value)


def read_done_items(graphql, owner, number, read_hidden_done):
    """Return only fully identified done cards; reject incomplete inventories."""
    cursor, seen, values, missing, project_id, field_spec = None, set(), {}, set(), None, None
    for _ in range(MAX_PAGES):
        data = graphql(PROJECT_BATCH_QUERY, {"owner": owner, "number": number, "after": cursor})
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
                done.update(read_hidden_done(field["id"], mapping, missing))
            return done
        if not _node(next_cursor) or next_cursor in seen:
            raise ValueError("Invalid batch Project cursor")
        cursor = next_cursor
        seen.add(cursor)
    raise ValueError("Batch Project page limit")
