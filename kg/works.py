"""Keep every paper accessible while counting a confirmed work only once."""


def key(node):
    if node.get("work_id"):
        return node["work_id"]
    # Missing assurance never licenses a merge, including on old snapshots.
    return "paper:" + str(node.get("slug") or node.get("id"))
