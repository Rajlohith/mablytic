"""2:1 contextual/preference mix for three-ad article placements.

Only narrows each candidate set; scoring stays with the existing bandit picker.
"""
import random
import re

_STOP = {"with", "from", "that", "this", "your", "after", "about", "into", "their", "what", "more"}


def _words(text):
    return {w for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in _STOP}


def select(pick, candidates, count, excluded, preferences, article, state, trace, rng=random):
    topics = _words(f"{article.title} {article.summary}")
    category = (article.category or "").lower()
    contextual = [a for a in candidates
                  if (a.category or "").lower() == category or topics & _words(a.title)]
    preferred = [a for a in candidates if (a.category or "").lower() in preferences]
    split = rng.choice([(2, 1), (1, 2)])
    chosen = []

    def take(pool, n, label):
        taken = {a.id for a in chosen}
        pool = [a for a in pool if a.id not in taken]
        if n <= 0 or not pool:
            return
        before = len(state)
        chosen.extend(pick(pool, min(n, len(pool)), set(excluded) | taken))
        for s in state[before:]:
            s["targeting_source"] = label

    take(contextual, split[0], "contextual")
    take(preferred, split[1], "preference")
    take(contextual, count - len(chosen), "contextual")
    take(preferred, count - len(chosen), "preference")
    take(candidates, count - len(chosen), "general")

    order = list(range(len(chosen)))
    rng.shuffle(order)
    for seq in (state, trace):  # keep per-slot metadata aligned with the ads
        if len(seq) == len(chosen):
            seq[:] = [seq[i] for i in order]
    return [chosen[i] for i in order]
