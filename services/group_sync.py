"""Group refresh policy and merge helpers, independent of the UI."""
import unicodedata


def should_auto_refresh(groups, enabled, recently_attempted=False):
    return not recently_attempted and (not groups or enabled)


def merge_groups(existing, discovered):
    merged = {str(g['id']): dict(g, stale=True) for g in existing if g.get('id')}
    for item in discovered:
        ident = str(item.get('group_id') or '').strip()
        if not ident:
            continue
        previous = merged.get(ident, {})
        merged[ident] = dict(previous, id=ident,
                            name=item.get('group_name') or previous.get('name') or ident,
                            checked=bool(previous.get('checked')), stale=False)
    return sorted(merged.values(), key=lambda g: (g.get('name') or '').casefold())


def matches_group(group, query):
    def fold(value):
        value = unicodedata.normalize('NFD', str(value).casefold()).replace('đ', 'd')
        return ''.join(c for c in value if not unicodedata.combining(c))
    return fold(query.strip()) in fold(f"{group.get('name', '')} {group.get('id', '')}")
