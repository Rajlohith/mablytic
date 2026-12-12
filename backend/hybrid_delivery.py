"""Fixed article-placement distribution. Only narrows each candidate set; scoring stays with the existing picker.

For a placement shown next to an article (count slots):
  * signed-in reader : count - count//3 ads relevant to the article, count//3 ads matching the reader's saved
                       preferences  (three slots: 2 relevant + 1 preference)
  * anonymous reader : only ads relevant to the article
Slots are never filled with unrelated ads: if too few ads qualify, fewer are returned. There is no random
split and no general fallback. "Relevant" is the same rule the rotation layer uses (ad_rotation.relevance_tier == 0).
Display order is shuffled so the preference ad is not always last; per-slot metadata stays aligned with the ads.
"""
import random

import ad_rotation


def select(pick, candidates, count, excluded, preferences, article, state, trace, rng=random, *,
           logged_in=False, ad_sections=None):
    ctx = ad_rotation.RotationContext(
        section=article.category or "",
        topic_text=f"{article.title} {article.summary}",
        ad_sections=ad_sections or {},
    )
    contextual = [a for a in candidates if ad_rotation.relevance_tier(a, ctx) == 0]
    preferred = [a for a in candidates if (a.category or "").lower() in preferences] if logged_in else []
    preference_slots = count // 3 if logged_in else 0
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
            s["selection_stage"] = label

    take(contextual, count - preference_slots, "contextual")
    take(preferred, preference_slots, "preference")

    order = list(range(len(chosen)))
    rng.shuffle(order)
    for seq in (state, trace):  # keep per-slot metadata aligned with the ads
        if len(seq) == len(chosen):
            seq[:] = [seq[i] for i in order]
    return [chosen[i] for i in order]
