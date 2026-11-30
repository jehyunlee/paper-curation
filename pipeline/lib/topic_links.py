"""Carry the browsing topic into paper pages.

Topic list, network and search pages link to ``../papers/<slug>/``. Tagging
those links with ``?topic=<topic>`` lets the paper page show that topic's
related papers and go back to that topic's list (review_to_html).
"""

import json


def paper_link_topic_script(topic: str) -> str:
    """A <script> that tags every paper-page link, including ones added later."""
    literal = json.dumps(topic).replace("</", "<\\/")
    return f"""<script>
(function () {{
  var Q = '?topic=' + encodeURIComponent({literal});
  var PAPER = /^\\.\\.\\/papers\\/[^\\/?#]+\\/(?:index\\.html)?$/;
  function tag(a) {{
    var href = a.getAttribute('href');
    if (href && PAPER.test(href)) a.setAttribute('href', href + Q);
  }}
  function scan(node) {{
    if (node.nodeType !== 1) return;
    if (node.tagName === 'A') tag(node);
    node.querySelectorAll('a[href^="../papers/"]').forEach(tag);
  }}
  scan(document.body);
  new MutationObserver(function (records) {{
    records.forEach(function (r) {{ r.addedNodes.forEach(scan); }});
  }}).observe(document.body, {{childList: true, subtree: true}});
}})();
</script>"""
