"""Rank evidence by service and section, independently for each natural-language need."""

from .knowledge import tokenize


def tokens(text):
    return {t for t in tokenize(text) if len(t) > 1 and not t.isdigit()}


def relevance(need, title):
    query, label = tokens(need), tokens(title)
    shared = query & label
    if not shared or not shared.difference({"遗失", "补领", "挂失", "申请", "办理", "申领", "登记", "领取"}):
        return 0
    if len(shared) == 1 and len(query) > 1 and len(label) > 2:
        return 0
    return 2 * len(shared) / (len(query) + len(label))


def rerank(groups, titles, goal):
    """Round-robin across needs. Do not let duplicate versions fill the pool."""
    rankings = []
    for need, hits in groups:
        ranked = []
        for rank, hit in enumerate(hits):
            name = titles.get(hit.matter) or hit.title
            if "补领" in need and "申领" in name and "补领" not in name:
                continue
            if "补发" in name and "签发" in need and "补发" not in need:
                continue
            match = relevance(need, name)
            if not match:
                continue
            section = hit.section
            if "咨询监督" in section or ("时限与收费" in section and goal in {"method", "eligibility"}):
                continue
            useful = ((goal == "eligibility" and "条件" in section) or
                      (goal == "method" and "办理方式" in section) or
                      (goal == "materials" and "材料" in section))
            score = match + 0.12 * useful + 0.06 / (rank + 1)
            ranked.append((score, hit))
        ranked.sort(key=lambda x: -x[0])
        if ranked:
            rankings.append([h for score, h in ranked if score >= ranked[0][0] * 0.82])
    chosen, seen, counts = [], set(), {}
    for i in range(max(map(len, rankings), default=0)):
        for ranking in rankings:
            if i >= len(ranking):
                continue
            hit = ranking[i]
            key = (hit.region, hit.url, hit.text)
            topic = hit.matter or hit.title
            if key in seen or counts.get(topic, 0) >= 2:
                continue
            chosen.append(hit)
            counts[topic] = counts.get(topic, 0) + 1
            seen.add(key)
            if len(chosen) == 6:
                return tuple(chosen)
    return tuple(chosen)
