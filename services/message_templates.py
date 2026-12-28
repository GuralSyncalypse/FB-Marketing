"""Render only supported recipient placeholders, leaving other braces intact."""


def render_message(content, recipient):
    name = str(recipient.get("name") or "bạn").strip() or "bạn"
    uid = str(recipient.get("user_id") or "")
    return content.replace("{ten}", name).replace("{uid}", uid)
