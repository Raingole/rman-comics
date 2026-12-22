import re


def chapter_sort_key(ch):
    title = str((ch.get("title") if isinstance(ch, dict) else ch) or "").strip()
    low = title.lower()
    if re.search(r"序章|预告|prologue|第\s*0\b|\bch(?:apter)?\s*0\b", low):
        return (0, 0.0, title)
    if re.search(r"番外|特典|extra|omake|后记|附赠|特别篇", low):
        m = re.search(r"(\d+(?:\.\d+)?)", low)
        return (3, float(m.group(1)) if m else 99999.0, title)
    if re.search(r"\bbook\b|\bvol(?:ume)?\b|单行本|第\s*\d+\s*卷|\d+\s*卷", low):
        m = re.search(r"(\d+(?:\.\d+)?)", low)
        return (2, float(m.group(1)) if m else 0.0, title)
    m = re.search(r"(\d+(?:\.\d+)?)", low)
    if m:
        return (1, float(m.group(1)), title)
    return (4, 999999.0, title)


def sort_chapters(chapters):
    if not chapters:
        return []
    seen = set()
    uniq = []
    for c in chapters:
        cid = str(c.get("id") or "") if isinstance(c, dict) else str(c)
        if cid and cid in seen:
            continue
        if cid:
            seen.add(cid)
        uniq.append(c)
    return sorted(uniq, key=chapter_sort_key)
