
import streamlit as st
import pandas as pd
import numpy as np
from supabase import create_client
from datetime import date, datetime, timezone


# ============================================================
# PAGE CONFIG
# ============================================================

st.set_page_config(
    page_title="Fencing Diary",
    page_icon="🤺",
    layout="centered",
)

supabase = create_client(
    st.secrets["SUPABASE_URL"],
    st.secrets["SUPABASE_KEY"],
)

st.title("🤺 Fencing Diary")
st.caption("v0.7.1 · Current and career strength")


# ============================================================
# GENERAL HELPERS
# ============================================================

def clean_text(value):
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def clean_int(value):
    if value is None or pd.isna(value) or clean_text(value) == "":
        return None
    return int(float(value))


def normalize_name(value):
    return " ".join(clean_text(value).casefold().split())


# Region filtering is a display operation, not a rating calculation.
ACT_REGION_NAMES = {"act", "australian capital territory"}
ACT_CLUB_NAMES = {
    "lancaster", "lancaster fencing club", "lancfc", "lfc",
    "maison", "maison escrime", "maison escrime fencing club", "mais", "maisefc",
    "masters", "masters fencing club", "mastfc", "mast",
    "anu", "anu fencing club", "australian national university fencing club",
    "canberra school of fencing", "csf",
}


def is_act_fencer(row):
    region = normalize_name(row.get("region"))
    if region:
        return region in ACT_REGION_NAMES
    return normalize_name(row.get("club")) in ACT_CLUB_NAMES


def regional_strength_view(leaderboard, act_only=False):
    """Preserve global ratings/ranks; add a rank within the displayed region."""
    return [
        dict(row, regional_rank=i)
        for i, row in enumerate(
            (row for row in leaderboard if not act_only or is_act_fencer(row)),
            start=1,
        )
    ]


def canonical_weapon(value):
    raw = normalize_name(value)
    if raw in {"epee", "épée"}:
        return "Épée"
    if raw == "foil":
        return "Foil"
    if raw in {"sabre", "saber"}:
        return "Sabre"
    return clean_text(value) or "Épée"


def competition_event_key(name, competition_date, weapon, event_name):
    """Stable identity for one event inside a tournament."""
    return "|".join([
        normalize_name(name),
        clean_text(competition_date),
        normalize_name(canonical_weapon(weapon)),
        normalize_name(event_name),
    ])


def get_result_icon(my_score, their_score):
    if my_score > their_score:
        return "🟢 W"
    if my_score < their_score:
        return "🔴 L"
    return "⚪ D"


def get_active_session():
    response = (
        supabase
        .table("sessions")
        .select("*")
        .is_("ended_at", "null")
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    return response.data[0] if response.data else None


def fetch_all_rows(table_name):
    rows = []
    last_id = None
    while True:
        query = supabase.table(table_name).select("*")
        if last_id is not None:
            query = query.gt("id", last_id)
        batch = query.order("id").limit(500).execute().data
        if not batch:
            return rows
        rows.extend(batch)
        next_id = batch[-1]["id"]
        if last_id is not None and next_id <= last_id:
            raise RuntimeError(f"{table_name} pagination failed to advance")
        last_id = next_id


def get_opponents():
    return sorted(fetch_all_rows("opponents"), key=lambda r: normalize_name(r.get("name")))


def get_me():
    response = (
        supabase
        .table("opponents")
        .select("*")
        .eq("is_me", True)
        .limit(1)
        .execute()
    )
    return response.data[0] if response.data else None


def opponent_map():
    return {row["id"]: row for row in get_opponents()}


def get_bouts():
    rows = (
        supabase
        .table("bouts")
        .select("*")
        .order("created_at", desc=True)
        .execute()
        .data
    )
    people = opponent_map()
    for row in rows:
        row["opponent"] = people.get(row.get("opponent_id"))
    return rows


def get_sessions():
    return sorted(fetch_all_rows("sessions"), key=lambda r: clean_text(r.get("session_date")), reverse=True)


def get_competitions():
    return sorted(fetch_all_rows("competitions"), key=lambda r: clean_text(r.get("competition_date")), reverse=True)


def get_competition_fencers(competition_id):
    rows = (
        supabase
        .table("competition_fencers")
        .select("*")
        .eq("competition_id", competition_id)
        .execute()
        .data
    )
    people = opponent_map()
    for row in rows:
        row["person"] = people.get(row.get("opponent_id"))
    return rows


def get_competition_bouts(competition_id):
    rows = (
        supabase
        .table("competition_bouts")
        .select("*")
        .eq("competition_id", competition_id)
        .order("id")
        .execute()
        .data
    )

    rows = dedupe_competition_bout_rows(rows)

    people = opponent_map()
    for row in rows:
        row["fencer_a"] = people.get(row.get("fencer_a_id"))
        row["fencer_b"] = people.get(row.get("fencer_b_id"))

    return rows


def canonical_bout_signature(stage, poule_number, round_name, a_id, score_a, b_id, score_b):
    stage = clean_text(stage)
    poule_number = clean_int(poule_number)
    round_name = clean_text(round_name)

    if a_id <= b_id:
        return (
            stage,
            poule_number,
            round_name,
            int(a_id),
            int(score_a),
            int(b_id),
            int(score_b),
        )

    return (
        stage,
        poule_number,
        round_name,
        int(b_id),
        int(score_b),
        int(a_id),
        int(score_a),
    )


def dedupe_competition_bout_rows(rows):
    """Return one row for each actual competition bout.

    This protects the UI from legacy duplicate rows already stored in
    Supabase, including the same bout entered with the fencers reversed.
    """
    unique_rows = []
    seen = set()

    for row in rows:
        try:
            signature = canonical_bout_signature(
                row.get("stage"),
                row.get("poule_number"),
                row.get("round_name"),
                row.get("fencer_a_id"),
                row.get("score_a"),
                row.get("fencer_b_id"),
                row.get("score_b"),
            )
        except (TypeError, ValueError):
            # Keep malformed legacy rows visible rather than crashing.
            unique_rows.append(row)
            continue

        # Identical scores against the same opponent in different events
        # are distinct bouts, not duplicate imports.
        event_signature = (row.get("competition_id"), signature)
        if event_signature in seen:
            continue

        seen.add(event_signature)
        unique_rows.append(row)

    return unique_rows


# ============================================================
# STRENGTH RANKING HELPERS
# ============================================================

STRENGTH_START_RATING = 1500.0
# Regularised Bradley–Terry-style fit on a fractional performance target.
# Ability is fitted on the natural log-odds scale, then converted to rating points.
STRENGTH_TOUCH_SHARE_WEIGHT = 0.50
STRENGTH_PRIOR_PRECISION = 1.0
STRENGTH_RATING_SCALE = 400.0 / np.log(10.0)
STRENGTH_ESTABLISHED_BOUTS = 10
STRENGTH_RECENCY_HALF_LIFE_DAYS = 60
STRENGTH_RECENCY_FLOOR = 0.02
STRENGTH_RECENT_FORM_DAYS = 90


def expected_score(rating_a, rating_b):
    return 1.0 / (
        1.0
        + 10.0 ** ((rating_b - rating_a) / 400.0)
    )


def competition_performance_score(score_a, score_b):
    """Symmetric score-sensitive performance target; 0.5 for a tied bout.

    Scores are normalized by total touches so 5-, 10- and 15-touch
    formats remain comparable. Official win/loss records are unchanged.
    """
    if score_a < 0 or score_b < 0:
        raise ValueError("Negative fencing score")
    result = 1.0 if score_a > score_b else 0.0 if score_a < score_b else 0.5
    total = score_a + score_b
    touch_share = score_a / total if total else 0.5
    return (1.0 - STRENGTH_TOUCH_SHARE_WEIGHT) * result + STRENGTH_TOUCH_SHARE_WEIGHT * touch_share


def parse_competition_date(value):
    raw = clean_text(value)

    if not raw:
        return None

    try:
        return datetime.fromisoformat(
            raw[:10]
        ).date()
    except (TypeError, ValueError):
        return None


def competition_recency_weight(
    competition_date,
    reference_date=None,
):
    """Return (weight, age_days) for the current-strength model.

    New results receive full weight. Older results decay exponentially
    toward STRENGTH_RECENCY_FLOOR instead of disappearing completely.
    """
    if reference_date is None:
        reference_date = date.today()

    comp_date = parse_competition_date(
        competition_date
    )

    if comp_date is None:
        return STRENGTH_RECENCY_FLOOR, 0

    age_days = max(
        0,
        (reference_date - comp_date).days,
    )

    decay = 0.5 ** (
        age_days
        / STRENGTH_RECENCY_HALF_LIFE_DAYS
    )

    weight = (
        STRENGTH_RECENCY_FLOOR
        + (
            1.0
            - STRENGTH_RECENCY_FLOOR
        )
        * decay
    )

    return weight, age_days


def get_all_competition_bouts():
    # Keyset pagination avoids silently losing bouts at the API row limit.
    rows = []
    last_id = None
    while True:
        query = supabase.table("competition_bouts").select("*")
        if last_id is not None:
            query = query.gt("id", last_id)
        page_rows = query.order("id").limit(500).execute().data
        if not page_rows:
            break
        rows.extend(page_rows)
        next_id = page_rows[-1]["id"]
        if last_id is not None and next_id <= last_id:
            raise RuntimeError("Competition bout pagination failed to advance")
        last_id = next_id
    return dedupe_competition_bout_rows(rows)


def network_bout_records(competitions, bouts, people, weapon, reference_date):
    """Only exact participant IDs, scores, weapon and event date affect the fit.

    Event identity/stage remain available for reporting and duplicate detection.
    Unknown dates have neutral recency weight but are flagged and omitted from history.
    """
    comps = {c["id"]: c for c in competitions}
    records = []
    for bout in bouts:
        comp = comps.get(bout.get("competition_id"))
        if not comp or canonical_weapon(comp.get("weapon")) != weapon:
            continue
        a, b = bout.get("fencer_a_id"), bout.get("fencer_b_id")
        if a == b or a not in people or b not in people:
            continue
        try:
            sa, sb = int(bout["score_a"]), int(bout["score_b"])
            if sa < 0 or sb < 0 or sa + sb == 0:
                continue
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        day = parse_competition_date(comp.get("competition_date"))
        if day and day > reference_date:
            continue
        records.append({"a": a, "b": b, "sa": sa, "sb": sb,
                        "target": competition_performance_score(sa, sb),
                        "date": day, "competition_id": comp["id"],
                        "competition": clean_text(comp.get("name")),
                        "event": clean_text(comp.get("event_name")),
                        "stage": clean_text(bout.get("stage")),
                        "round": clean_text(bout.get("round_name"))})
    # Stable numeric input order, independent of event seeding or stored row order.
    return sorted(records, key=lambda r: (r["date"] or date.min, min(r["a"], r["b"]),
                  max(r["a"], r["b"]), r["sa"] if r["a"] < r["b"] else r["sb"],
                  r["sb"] if r["a"] < r["b"] else r["sa"]))


def fit_opponent_network(records, reference_date, career=False):
    """Minimise weighted fractional logistic loss + Gaussian prior.

    Each edge compares two specific fencer IDs. All edges are fitted together.
    A diagonal-preconditioned gradient step has a global curvature bound;
    the positive prior makes the objective strictly convex, including isolated
    components and unbeaten fencers. No dependencies beyond pandas/numpy.
    """
    ids = sorted({r[k] for r in records for k in ("a", "b")})
    n = len(ids)
    if not n:
        return {}, {}, {}
    index = {fid: i for i, fid in enumerate(ids)}
    a = np.array([index[r["a"]] for r in records], dtype=int)
    b = np.array([index[r["b"]] for r in records], dtype=int)
    y = np.array([r["target"] for r in records], dtype=float)
    w = (np.ones(len(records), dtype=float) if career else
         np.array([competition_recency_weight(r["date"], reference_date)[0] for r in records]))
    degree = np.bincount(a, weights=w, minlength=n) + np.bincount(b, weights=w, minlength=n)
    prior = STRENGTH_PRIOR_PRECISION
    theta = np.zeros(n)
    for _ in range(10000):
        prob = 1.0 / (1.0 + np.exp(-np.clip(theta[a] - theta[b], -60, 60)))
        residual = w * (prob - y)
        grad = (np.bincount(a, weights=residual, minlength=n)
                - np.bincount(b, weights=residual, minlength=n) + prior * theta)
        if np.max(np.abs(grad)) < 1e-8:
            break
        theta -= grad / (prior + 0.5 * degree)
    else:
        raise RuntimeError("Opponent-network rating fit failed to converge")

    # Identify connected components. Relative ratings between disconnected
    # components are prior-anchored, not demonstrated by actual bout evidence.
    links = {fid: set() for fid in ids}
    for r in records:
        links[r["a"]].add(r["b"])
        links[r["b"]].add(r["a"])
    components = {}
    for fid in ids:
        if fid in components:
            continue
        stack = [fid]
        group = {fid}
        while stack:
            for other in links[stack.pop()]:
                if other not in group:
                    group.add(other)
                    stack.append(other)
        for member in group:
            components[member] = (fid, len(group))
    return ({fid: float(STRENGTH_START_RATING + STRENGTH_RATING_SCALE * theta[i])
             for i, fid in enumerate(ids)}, links, components)


def calculate_strength_rankings():
    """Current fit plus date-by-date historical fits (no future bouts in history)."""
    competitions = get_competitions()
    all_bouts = get_all_competition_bouts()
    people = opponent_map()
    reference_date = date.today()
    results = {}
    for weapon in ("Épée", "Foil", "Sabre"):
        records = network_bout_records(competitions, all_bouts, people, weapon, reference_date)
        ratings, links, components = fit_opponent_network(records, reference_date)
        career_ratings, _, _ = fit_opponent_network(records, reference_date, career=True)
        career_order = sorted(career_ratings, key=lambda fid: (-round(career_ratings[fid], 7), fid))
        career_ranks = {fid: i + 1 for i, fid in enumerate(career_order)}
        by_person = {fid: [] for fid in ratings}
        for r in records:
            by_person[r["a"]].append(r)
            by_person[r["b"]].append(r)
        history = {fid: [] for fid in ratings}
        dated = {}
        for r in records:
            if r["date"] is not None:
                dated.setdefault(r["date"], []).append(r)
        cumulative = []
        previous = {}
        for day, day_records in sorted(dated.items()):
            cumulative.extend(day_records)
            day_ratings, _, _ = fit_opponent_network(cumulative, day)
            participants = {r[k] for r in day_records for k in ("a", "b")}
            for fid in participants:
                names = sorted({r["competition"] for r in day_records if fid in (r["a"], r["b"])})
                history[fid].append({"date": day.isoformat(), "competition": "; ".join(names),
                                     "stage": "All bouts on date", "rating": day_ratings[fid],
                                     "change": day_ratings[fid] - previous.get(fid, STRENGTH_START_RATING)})
            previous = day_ratings
        leaderboard = []
        for fid, rating in ratings.items():
            person = people[fid]
            mine = by_person[fid]
            wins = losses = draws = recent_wins = recent_losses = recent_draws = 0
            effective = 0.0
            latest = None
            opponent_evidence = []
            for r in mine:
                other = r["b"] if r["a"] == fid else r["a"]
                sa, sb = (r["sa"], r["sb"]) if r["a"] == fid else (r["sb"], r["sa"])
                actual = competition_performance_score(sa, sb)
                expected = expected_score(rating, ratings[other])
                weight, age = competition_recency_weight(r["date"], reference_date)
                effective += weight
                recent = r["date"] is not None and age <= STRENGTH_RECENT_FORM_DAYS
                wins += sa > sb; losses += sa < sb; draws += sa == sb
                recent_wins += recent and sa > sb
                recent_losses += recent and sa < sb
                recent_draws += recent and sa == sb
                if r["date"] is not None and (latest is None or r["date"] >= latest["date"]):
                    latest = r
                opponent_evidence.append({"date": r["date"].isoformat() if r["date"] else "Unknown",
                    "opponent_id": other, "opponent": people[other]["name"], "opponent_rating": ratings[other],
                    "score": f"{sa}–{sb}", "result": "W" if sa > sb else "L" if sa < sb else "D",
                    "actual": actual, "expected": expected, "residual": actual - expected,
                    "weight": weight, "competition": r["competition"], "stage": r["stage"]})
            recent_bouts = recent_wins + recent_losses + recent_draws
            # Evidence coverage indicator, not a statistical probability or interval.
            # Repeated bouts against one person do not establish broad network coverage.
            confidence = min(99.0, 100 * (1 - 0.5 ** (effective / 8.0)) * min(1.0, len(links[fid]) / 5.0))
            leaderboard.append({"fencer_id": fid, "name": person["name"],
                "club": clean_text(person.get("club")), "region": clean_text(person.get("region")),
                "official_rank": person.get("official_rank"), "rating": rating, "bouts": len(mine),
                "career_rating": career_ratings[fid], "career_rank": career_ranks[fid],
                "current_vs_career": rating - career_ratings[fid],
                "wins": wins, "losses": losses, "draws": draws, "win_rate": 100 * wins / len(mine),
                "status": ("Stale: no recent bouts" if not recent_bouts else
                           "Established" if effective >= STRENGTH_ESTABLISHED_BOUTS and len(links[fid]) >= 5
                           else "Provisional"),
                "effective_bouts": effective, "confidence": confidence,
                "recent_bouts": recent_bouts, "recent_wins": recent_wins, "recent_losses": recent_losses,
                "recent_draws": recent_draws, "recent_win_rate": 100 * recent_wins / recent_bouts if recent_bouts else 0,
                "last_comp_change": history[fid][-1]["change"] if history[fid] else 0.0,
                "last_competition_date": latest["date"].isoformat() if latest else "",
                "last_competition_name": latest["competition"] if latest else "",
                "unique_opponents": len(links[fid]), "component_id": components[fid][0],
                "component_size": components[fid][1], "opponent_evidence": opponent_evidence})
        leaderboard.sort(key=lambda r: (-round(r["rating"], 7), -r["bouts"], normalize_name(r["name"]), r["fencer_id"]))
        for rank, row in enumerate(leaderboard, 1):
            row["rank"] = rank
        results[weapon] = {"leaderboard": leaderboard, "by_id": {r["fencer_id"]: r for r in leaderboard},
                           "history": history, "competition_count": len({r["competition_id"] for r in records}),
                           "bout_count": len(records), "component_count": len({c[0] for c in components.values()}),
                           "undated_bouts": sum(r["date"] is None for r in records)}
    return results


# ============================================================
# PERSONAL CURRENT-FORM MODEL
# ============================================================

# This is deliberately separate from the competition leaderboard.
# Training bouts can move YOUR current-form estimate, but never alter
# the objective competition rating of an opponent.
FORM_TRAINING_K_FACTOR = 28.0
FORM_TRAINING_HALF_LIFE_DAYS = 75
FORM_TRAINING_FLOOR = 0.05
FORM_RECENT_DAYS = 90
FORM_MARGIN_BONUS_CAP = 0.15


def training_recency_weight(session_date, reference_date=None):
    """Return (weight, age_days) for a training session.

    Training is intended to describe current form, so it decays much faster
    than competition evidence.
    """
    if reference_date is None:
        reference_date = date.today()

    session_day = parse_competition_date(
        session_date
    )

    if session_day is None:
        return 1.0, 0

    age_days = max(
        0,
        (reference_date - session_day).days,
    )

    decay = 0.5 ** (
        age_days
        / FORM_TRAINING_HALF_LIFE_DAYS
    )

    weight = (
        FORM_TRAINING_FLOOR
        + (
            1.0
            - FORM_TRAINING_FLOOR
        )
        * decay
    )

    return weight, age_days


def training_margin_multiplier(my_score, their_score):
    """Small score-margin adjustment, capped so W/L remains the main signal."""
    try:
        my_score = int(my_score)
        their_score = int(their_score)
    except (TypeError, ValueError):
        return 1.0

    maximum_score = max(
        my_score,
        their_score,
        1,
    )

    relative_margin = min(
        1.0,
        abs(my_score - their_score)
        / maximum_score,
    )

    return (
        1.0
        + FORM_MARGIN_BONUS_CAP
        * relative_margin
    )


def actual_bout_score(my_score, their_score):
    if my_score > their_score:
        return 1.0
    if my_score < their_score:
        return 0.0
    return 0.5


def form_performance_label(actual_points, expected_points, rated_bouts):
    if not rated_bouts:
        return "No rated bouts"

    gap_per_bout = (
        actual_points - expected_points
    ) / rated_bouts

    if gap_per_bout >= 0.25:
        return "Excellent"
    if gap_per_bout >= 0.10:
        return "Above expectation"
    if gap_per_bout > -0.10:
        return "As expected"
    if gap_per_bout > -0.25:
        return "Below expectation"
    return "Well below expectation"


def calculate_my_current_form(strength_data=None):
    """Estimate the user's CURRENT strength from recent training.

    Competition strength remains the objective public-style rating.
    This model starts from the user's competition rating, then updates only
    the user's estimate from training/lesson bouts against competition-rated
    opponents.

    Opponent ratings NEVER move because of training.
    """
    me = get_me()

    if not me:
        return None

    if strength_data is None:
        strength_data = calculate_strength_rankings()

    sessions = get_sessions()
    session_by_id = {
        row["id"]: row
        for row in sessions
    }

    bouts = sorted(fetch_all_rows("bouts"), key=lambda r: (clean_text(r.get("created_at")), r["id"]))

    bouts_by_session = {}

    for bout in bouts:
        session_id = bout.get("session_id")

        if session_id is None:
            continue

        bouts_by_session.setdefault(
            session_id,
            [],
        ).append(bout)

    reference_date = date.today()
    weapon_results = {}

    for weapon in (
        "Épée",
        "Foil",
        "Sabre",
    ):
        weapon_strength = strength_data[
            weapon
        ]

        competition_row = (
            weapon_strength["by_id"].get(
                me["id"]
            )
        )

        competition_rating = (
            competition_row["rating"]
            if competition_row
            else STRENGTH_START_RATING
        )

        competition_confidence = (
            competition_row["confidence"]
            if competition_row
            else 0.0
        )

        current_rating = float(
            competition_rating
        )

        session_groups = []

        for session_id, session_bouts in bouts_by_session.items():
            session = session_by_id.get(
                session_id
            )

            if not session:
                continue

            if canonical_weapon(
                session.get("weapon")
            ) != weapon:
                continue

            # Imported competition data is the authoritative competition signal.
            # Avoid counting a manually logged competition session a second time.
            if normalize_name(
                session.get("session_type")
            ) == "competition":
                continue

            rated_bouts = []

            for bout in session_bouts:
                opponent_row = (
                    weapon_strength[
                        "by_id"
                    ].get(
                        bout.get(
                            "opponent_id"
                        )
                    )
                )

                if not opponent_row or bout.get("opponent_id") == me["id"]:
                    continue
                try:
                    sa, sb = int(bout["my_score"]), int(bout["opponent_score"])
                    if min(sa, sb) < 0 or sa + sb == 0:
                        continue
                except (KeyError, TypeError, ValueError, OverflowError):
                    continue
                bout = dict(bout, my_score=sa, opponent_score=sb)

                rated_bouts.append(
                    (
                        bout,
                        opponent_row,
                    )
                )

            if rated_bouts:
                session_groups.append(
                    (
                        session,
                        rated_bouts,
                    )
                )

        session_groups.sort(
            key=lambda item: (
                clean_text(
                    item[0].get(
                        "session_date"
                    )
                ),
                item[0].get(
                    "id",
                    0,
                ),
            )
        )

        session_summaries = {}
        history = []

        effective_training_bouts = 0.0
        total_rated_bouts = 0

        recent_rated_bouts = 0
        recent_wins = 0
        recent_losses = 0
        recent_draws = 0
        recent_actual_points = 0.0
        recent_expected_points = 0.0

        for session, rated_bouts in session_groups:
            recency_weight, age_days = (
                training_recency_weight(
                    session.get(
                        "session_date"
                    ),
                    reference_date,
                )
            )

            rating_before = (
                current_rating
            )

            delta = 0.0
            expected_points = 0.0
            actual_points = 0.0
            opponent_rating_total = 0.0

            session_wins = 0
            session_losses = 0
            session_draws = 0

            for bout, opponent_row in rated_bouts:
                opponent_rating = float(
                    opponent_row["rating"]
                )

                expected = expected_score(
                    rating_before,
                    opponent_rating,
                )

                actual = actual_bout_score(
                    bout["my_score"],
                    bout["opponent_score"],
                )

                margin_multiplier = (
                    training_margin_multiplier(
                        bout["my_score"],
                        bout["opponent_score"],
                    )
                )

                delta += (
                    FORM_TRAINING_K_FACTOR
                    * recency_weight
                    * margin_multiplier
                    * (
                        actual - expected
                    )
                )

                expected_points += expected
                actual_points += actual
                opponent_rating_total += (
                    opponent_rating
                )

                if actual == 1.0:
                    session_wins += 1
                elif actual == 0.0:
                    session_losses += 1
                else:
                    session_draws += 1

            current_rating += delta

            rated_count = len(
                rated_bouts
            )

            effective_training_bouts += (
                recency_weight
                * rated_count
            )

            total_rated_bouts += rated_count

            if (
                age_days
                <= FORM_RECENT_DAYS
            ):
                recent_rated_bouts += (
                    rated_count
                )
                recent_wins += (
                    session_wins
                )
                recent_losses += (
                    session_losses
                )
                recent_draws += (
                    session_draws
                )
                recent_actual_points += (
                    actual_points
                )
                recent_expected_points += (
                    expected_points
                )

            summary = {
                "session_id": session["id"],
                "date": clean_text(
                    session.get(
                        "session_date"
                    )
                ),
                "session_type": clean_text(
                    session.get(
                        "session_type"
                    )
                ),
                "location": clean_text(
                    session.get(
                        "location"
                    )
                ),
                "weapon": weapon,
                "rated_bouts": rated_count,
                "wins": session_wins,
                "losses": session_losses,
                "draws": session_draws,
                "actual_points": actual_points,
                "expected_points": expected_points,
                "over_expected": (
                    actual_points
                    - expected_points
                ),
                "average_opponent_rating": (
                    opponent_rating_total
                    / rated_count
                    if rated_count
                    else 0.0
                ),
                "form_before": rating_before,
                "form_after": current_rating,
                "form_change": delta,
                "recency_weight": recency_weight,
                "age_days": age_days,
                "label": form_performance_label(
                    actual_points,
                    expected_points,
                    rated_count,
                ),
            }

            session_summaries[
                session["id"]
            ] = summary

            history.append(
                summary
            )

        training_confidence = (
            100.0
            * (
                1.0
                - 0.5 ** (
                    effective_training_bouts
                    / 6.0
                )
            )
            if effective_training_bouts
            else 0.0
        )

        training_confidence = min(
            98.0,
            training_confidence,
        )

        if total_rated_bouts:
            combined_confidence = (
                100.0
                * (
                    1.0
                    - (
                        1.0
                        - competition_confidence
                        / 100.0
                    )
                    * (
                        1.0
                        - training_confidence
                        / 100.0
                    )
                )
            )
        else:
            combined_confidence = (
                competition_confidence
            )

        leaderboard = (
            weapon_strength[
                "leaderboard"
            ]
        )

        has_competition_rating = (
            competition_row
            is not None
        )

        has_evidence = (
            has_competition_rating
            or total_rated_bouts > 0
        )

        estimated_rank = None
        ranking_pool_size = 0

        if has_evidence:
            other_ratings = [
                row["rating"]
                for row in leaderboard
                if row["fencer_id"]
                != me["id"]
            ]

            estimated_rank = (
                1
                + sum(
                    1
                    for rating in other_ratings
                    if rating
                    > current_rating
                )
            )

            ranking_pool_size = (
                len(other_ratings)
                + 1
            )

        weapon_results[weapon] = {
            "has_evidence": has_evidence,
            "competition_rating": (
                competition_rating
            ),
            "competition_rank": (
                competition_row["rank"]
                if competition_row
                else None
            ),
            "competition_confidence": (
                competition_confidence
            ),
            "current_form_rating": (
                current_rating
            ),
            "form_delta": (
                current_rating
                - competition_rating
            ),
            "estimated_rank": (
                estimated_rank
            ),
            "ranking_pool_size": (
                ranking_pool_size
            ),
            "confidence": min(
                99.0,
                combined_confidence,
            ),
            "training_confidence": (
                training_confidence
            ),
            "effective_training_bouts": (
                effective_training_bouts
            ),
            "rated_training_bouts": (
                total_rated_bouts
            ),
            "recent_rated_bouts": (
                recent_rated_bouts
            ),
            "recent_wins": recent_wins,
            "recent_losses": recent_losses,
            "recent_draws": recent_draws,
            "recent_actual_points": (
                recent_actual_points
            ),
            "recent_expected_points": (
                recent_expected_points
            ),
            "recent_over_expected": (
                recent_actual_points
                - recent_expected_points
            ),
            "history": history,
            "by_session": (
                session_summaries
            ),
        }

    return {
        "me": me,
        "weapons": weapon_results,
    }


def my_expected_win_chance(
    opponent_id,
    weapon,
    form_data=None,
    strength_data=None,
):
    """Expected training-bout win chance using MY current form estimate."""
    if strength_data is None:
        strength_data = (
            calculate_strength_rankings()
        )

    if form_data is None:
        form_data = (
            calculate_my_current_form(
                strength_data
            )
        )

    if not form_data:
        return None

    my_weapon = (
        form_data[
            "weapons"
        ].get(
            weapon
        )
    )

    opponent_row = (
        strength_data[
            weapon
        ]["by_id"].get(
            opponent_id
        )
    )

    if (
        not my_weapon
        or not my_weapon[
            "has_evidence"
        ]
        or not opponent_row
    ):
        return None

    return expected_score(
        my_weapon[
            "current_form_rating"
        ],
        opponent_row[
            "rating"
        ],
    )



# ============================================================
# IMPORT HELPERS
# ============================================================

IMPORT_REQUIRED_COLUMNS = {
    "row_type",
    "competition_name",
    "competition_date",
    "weapon",
    "name",
    "club",
    "region",
    "initial_seed",
    "de_seed",
    "final_place",
    "final_place_label",
    "stage",
    "poule_number",
    "round_name",
    "fencer_a",
    "score_a",
    "fencer_b",
    "score_b",
}


def validate_import(df):
    missing = sorted(IMPORT_REQUIRED_COLUMNS - set(df.columns))
    errors = []

    if missing:
        errors.append("Missing columns: " + ", ".join(missing))
        return errors

    row_types = {
        normalize_name(x).upper()
        for x in df["row_type"].dropna().tolist()
    }

    if "COMPETITION" not in row_types:
        errors.append("No COMPETITION row found.")

    if "FENCER" not in row_types:
        errors.append("No FENCER rows found.")

    if "BOUT" not in row_types:
        errors.append("No BOUT rows found.")

    competition_rows = df[
        df["row_type"].astype(str).str.upper() == "COMPETITION"
    ]

    if len(competition_rows) != 1:
        errors.append(
            f"Expected exactly 1 COMPETITION row, found {len(competition_rows)}."
        )

    return errors


def parse_import(df):
    work = df.copy()
    work["row_type"] = work["row_type"].astype(str).str.upper().str.strip()

    competition_row = work[work["row_type"] == "COMPETITION"].iloc[0]

    competition = {
        "name": clean_text(competition_row.get("competition_name")),
        "competition_date": clean_text(competition_row.get("competition_date")),
        "event_name": clean_text(competition_row.get("event_name")),
        "weapon": canonical_weapon(competition_row.get("weapon")),
        "location": clean_text(competition_row.get("location")),
        "level": clean_text(competition_row.get("level")),
        "field_size": clean_int(competition_row.get("field_size")),
    }

    fencer_rows = work[work["row_type"] == "FENCER"]
    fencers = []

    for _, row in fencer_rows.iterrows():
        name = clean_text(row.get("name"))
        if not name:
            continue

        fencers.append({
            "source_name": clean_text(row.get("source_name")),
            "name": name,
            "club": clean_text(row.get("club")),
            "region": clean_text(row.get("region")),
            "initial_seed": clean_int(row.get("initial_seed")),
            "de_seed": clean_int(row.get("de_seed")),
            "final_place": clean_int(row.get("final_place")),
            "final_place_label": clean_text(row.get("final_place_label")),
        })

    bout_rows = work[work["row_type"] == "BOUT"]
    bouts = []

    for _, row in bout_rows.iterrows():
        fencer_a = clean_text(row.get("fencer_a"))
        fencer_b = clean_text(row.get("fencer_b"))

        if not fencer_a or not fencer_b:
            continue

        bouts.append({
            "stage": clean_text(row.get("stage")),
            "poule_number": clean_int(row.get("poule_number")),
            "round_name": clean_text(row.get("round_name")),
            "fencer_a": fencer_a,
            "score_a": clean_int(row.get("score_a")),
            "fencer_b": fencer_b,
            "score_b": clean_int(row.get("score_b")),
        })

    return competition, fencers, bouts


def find_existing_competition(comp):
    """Find one exact fencing event.

    An event is identified by:
    tournament name + date + weapon + event_name.

    This deliberately does NOT depend on an event_key database column, so
    the importer still works even if that optional migration was not applied.
    """
    query = (
        supabase
        .table("competitions")
        .select("*")
        .eq("name", comp["name"])
        .eq("competition_date", comp["competition_date"])
        .eq("weapon", comp["weapon"])
    )

    if comp.get("event_name"):
        query = query.eq(
            "event_name",
            comp["event_name"],
        )
    else:
        query = query.is_(
            "event_name",
            "null",
        )

    result = (
        query
        .limit(1)
        .execute()
    )

    return result.data[0] if result.data else None


def find_exact_opponent(imported_fencer, existing_opponents):
    imported_names = {
        normalize_name(imported_fencer["name"]),
        normalize_name(imported_fencer.get("source_name")),
    }
    imported_names.discard("")

    matches = []

    for opponent in existing_opponents:
        if normalize_name(opponent["name"]) in imported_names:
            matches.append(opponent)

    if len(matches) == 1:
        return matches[0]

    return None


def import_competition_data(comp, imported_fencers, imported_bouts, name_choices):
    existing_comp = find_existing_competition(comp)

    competition_payload = {
        "name": comp["name"],
        "competition_date": comp["competition_date"],
        "event_name": comp["event_name"] or None,
        "weapon": comp["weapon"],
        "location": comp["location"] or None,
        "level": comp["level"] or None,
        "field_size": comp["field_size"],
    }

    if existing_comp:
        competition_id = existing_comp["id"]

        supabase.table("competitions").update(
            competition_payload
        ).eq(
            "id",
            competition_id
        ).execute()

        competition_created = False

    else:
        result = (
            supabase
            .table("competitions")
            .insert(competition_payload)
            .execute()
        )

        competition_id = result.data[0]["id"]
        competition_created = True

    existing_opponents = get_opponents()
    opponent_by_id = {row["id"]: row for row in existing_opponents}
    opponent_by_norm_name = {
        normalize_name(row["name"]): row
        for row in existing_opponents
    }

    imported_name_to_id = {}
    new_fencer_count = 0

    for index, fencer in enumerate(imported_fencers):
        exact = find_exact_opponent(fencer, existing_opponents)

        if exact:
            opponent_id = exact["id"]

            update_payload = {}

            if fencer["club"] and not clean_text(exact.get("club")):
                update_payload["club"] = fencer["club"]

            if fencer["region"] and not clean_text(exact.get("region")):
                update_payload["region"] = fencer["region"]

            if not clean_text(exact.get("weapon")):
                update_payload["weapon"] = comp["weapon"]

            if update_payload:
                supabase.table("opponents").update(
                    update_payload
                ).eq(
                    "id",
                    opponent_id
                ).execute()

        else:
            selected = name_choices.get(index, "➕ Create new fencer")

            if selected != "➕ Create new fencer":
                match = opponent_by_norm_name.get(normalize_name(selected))

                if not match:
                    raise ValueError(
                        f"Could not resolve selected match for {fencer['name']}."
                    )

                opponent_id = match["id"]

            else:
                result = (
                    supabase
                    .table("opponents")
                    .insert({
                        "name": fencer["name"],
                        "club": fencer["club"] or None,
                        "region": fencer["region"] or None,
                        "handedness": "Unknown",
                        "weapon": comp["weapon"],
                    })
                    .execute()
                )

                opponent_id = result.data[0]["id"]
                new_fencer_count += 1

                new_person = result.data[0]
                existing_opponents.append(new_person)
                opponent_by_id[opponent_id] = new_person
                opponent_by_norm_name[normalize_name(new_person["name"])] = new_person

        imported_name_to_id[normalize_name(fencer["name"])] = opponent_id

        if fencer.get("source_name"):
            imported_name_to_id[
                normalize_name(fencer["source_name"])
            ] = opponent_id

    existing_comp_fencers = get_competition_fencers(competition_id)
    comp_fencer_by_opponent = {
        row["opponent_id"]: row
        for row in existing_comp_fencers
    }

    competition_fencer_adds = 0
    competition_fencer_updates = 0

    for fencer in imported_fencers:
        opponent_id = imported_name_to_id[normalize_name(fencer["name"])]

        payload = {
            "initial_seed": fencer["initial_seed"],
            "de_seed": fencer["de_seed"],
            "seed": fencer["de_seed"],
            "final_place": fencer["final_place"],
            "final_place_label": (
                fencer["final_place_label"] or
                (str(fencer["final_place"]) if fencer["final_place"] else None)
            ),
        }

        if opponent_id in comp_fencer_by_opponent:
            row_id = comp_fencer_by_opponent[opponent_id]["id"]

            supabase.table("competition_fencers").update(
                payload
            ).eq(
                "id",
                row_id
            ).execute()

            competition_fencer_updates += 1

        else:
            supabase.table("competition_fencers").insert({
                "competition_id": competition_id,
                "opponent_id": opponent_id,
                **payload,
            }).execute()

            competition_fencer_adds += 1

    existing_bouts = get_competition_bouts(competition_id)

    existing_signatures = {
        canonical_bout_signature(
            row.get("stage"),
            row.get("poule_number"),
            row.get("round_name"),
            row["fencer_a_id"],
            row["score_a"],
            row["fencer_b_id"],
            row["score_b"],
        )
        for row in existing_bouts
    }

    added_bouts = 0
    skipped_bouts = 0

    for bout in imported_bouts:
        a_id = imported_name_to_id.get(normalize_name(bout["fencer_a"]))
        b_id = imported_name_to_id.get(normalize_name(bout["fencer_b"]))

        if a_id is None or b_id is None:
            raise ValueError(
                f"Could not match bout: {bout['fencer_a']} vs {bout['fencer_b']}."
            )

        if bout["score_a"] is None or bout["score_b"] is None:
            raise ValueError(
                f"Missing score for {bout['fencer_a']} vs {bout['fencer_b']}."
            )

        signature = canonical_bout_signature(
            bout["stage"],
            bout["poule_number"],
            bout["round_name"],
            a_id,
            bout["score_a"],
            b_id,
            bout["score_b"],
        )

        if signature in existing_signatures:
            skipped_bouts += 1
            continue

        supabase.table("competition_bouts").insert({
            "competition_id": competition_id,
            "fencer_a_id": a_id,
            "fencer_b_id": b_id,
            "score_a": bout["score_a"],
            "score_b": bout["score_b"],
            "stage": bout["stage"],
            "poule_number": bout["poule_number"],
            "round_name": bout["round_name"] or None,
        }).execute()

        existing_signatures.add(signature)
        added_bouts += 1

    return {
        "competition_id": competition_id,
        "competition_created": competition_created,
        "new_fencers": new_fencer_count,
        "competition_fencer_adds": competition_fencer_adds,
        "competition_fencer_updates": competition_fencer_updates,
        "added_bouts": added_bouts,
        "skipped_bouts": skipped_bouts,
    }


# ============================================================
# SIDEBAR
# ============================================================

page = st.sidebar.radio(
    "Menu",
    [
        "🏠 Dashboard",
        "🤺 Current Session",
        "👤 Opponents",
        "🏆 Competitions",
        "📈 Strength Rankings",
        "📊 My Form",
        "📚 Session History",
        "📖 Bout History",
    ],
)


# ============================================================
# DASHBOARD
# ============================================================

if page == "🏠 Dashboard":
    st.header("Your Fencing")

    bouts = get_bouts()
    sessions = get_sessions()

    total_bouts = len(bouts)
    wins = losses = draws = 0
    touches_for = touches_against = 0
    feeling_total = feeling_count = 0

    for bout in bouts:
        my_score = bout["my_score"]
        their_score = bout["opponent_score"]

        touches_for += my_score
        touches_against += their_score

        if my_score > their_score:
            wins += 1
        elif my_score < their_score:
            losses += 1
        else:
            draws += 1

        if bout.get("feeling") is not None:
            feeling_total += bout["feeling"]
            feeling_count += 1

    win_rate = (wins / total_bouts * 100) if total_bouts else 0
    average_margin = (
        (touches_for - touches_against) / total_bouts
        if total_bouts
        else 0
    )
    average_feeling = (
        feeling_total / feeling_count
        if feeling_count
        else 0
    )

    completed_sessions = [
        session
        for session in sessions
        if session.get("ended_at")
    ]

    col1, col2 = st.columns(2)
    col1.metric("Total bouts", total_bouts)
    col2.metric("Win rate", f"{win_rate:.0f}%")

    col3, col4 = st.columns(2)
    col3.metric("Record", f"{wins}W – {losses}L")
    col4.metric("Avg margin", f"{average_margin:+.2f}")

    col5, col6 = st.columns(2)
    col5.metric("Sessions", len(completed_sessions))
    col6.metric("Avg fencing", f"{average_feeling:.1f}/10")

    st.divider()
    st.subheader("Recent form")

    recent_bouts = bouts[:10]

    if recent_bouts:
        form = ""
        recent_wins = recent_losses = 0

        for bout in reversed(recent_bouts):
            if bout["my_score"] > bout["opponent_score"]:
                form += "🟢 "
                recent_wins += 1
            elif bout["my_score"] < bout["opponent_score"]:
                form += "🔴 "
                recent_losses += 1
            else:
                form += "⚪ "

        st.write(form)
        st.caption(
            f"Last {len(recent_bouts)} bouts: "
            f"{recent_wins}W – {recent_losses}L"
        )
    else:
        st.info("No bouts yet.")

    st.divider()
    st.subheader("Most fenced opponents")

    stats = {}

    for bout in bouts:
        person = bout.get("opponent")
        if not person:
            continue

        name = person["name"]
        stats.setdefault(name, {"bouts": 0, "wins": 0, "losses": 0})
        stats[name]["bouts"] += 1

        if bout["my_score"] > bout["opponent_score"]:
            stats[name]["wins"] += 1
        elif bout["my_score"] < bout["opponent_score"]:
            stats[name]["losses"] += 1

    for name, values in sorted(
        stats.items(),
        key=lambda x: x[1]["bouts"],
        reverse=True,
    )[:5]:
        st.write(
            f"**{name}** — {values['bouts']} bouts • "
            f"{values['wins']}W–{values['losses']}L"
        )

    st.divider()
    st.subheader("Current competitive strength")

    me = get_me()

    if not me:
        st.info(
            "Set your own fencer profile in Opponents to show "
            "your competition strength ranking."
        )
    else:
        strength_data = calculate_strength_rankings()

        my_strength_rows = []

        for weapon_name in (
            "Épée",
            "Foil",
            "Sabre",
        ):
            rating_row = (
                strength_data[
                    weapon_name
                ]["by_id"].get(
                    me["id"]
                )
            )

            if rating_row:
                my_strength_rows.append(
                    (
                        weapon_name,
                        rating_row,
                    )
                )

        if not my_strength_rows:
            st.caption(
                "No imported competition bouts are linked to "
                "your profile yet, so you do not have a strength rating."
            )
        else:
            for weapon_name, rating_row in my_strength_rows:
                col_a, col_b, col_c = st.columns(3)

                with col_a:
                    st.metric(
                        f"{weapon_name} rank",
                        f"#{rating_row['rank']}",
                    )

                with col_b:
                    st.metric(
                        "Strength",
                        f"{rating_row['rating']:.0f}",
                        delta=(
                            f"{rating_row['last_comp_change']:+.0f} "
                            "last rated day"
                        ),
                    )

                with col_c:
                    st.metric(
                        "Evidence coverage",
                        f"{rating_row['confidence']:.0f}%",
                    )

                st.caption(
                    f"Recent {STRENGTH_RECENT_FORM_DAYS}d: "
                    f"{rating_row['recent_wins']}W–"
                    f"{rating_row['recent_losses']}L • "
                    f"{rating_row['bouts']} total bouts • "
                    f"{rating_row['status']}"
                )
                st.caption(f"Career strength: {rating_row['career_rating']:.0f} • "
                           f"Career overall rank #{rating_row['career_rank']} • "
                           f"Current − career: {rating_row['current_vs_career']:+.0f}")

    st.divider()
    st.subheader("Current form estimate")

    me = get_me()

    if not me:
        st.info(
            "Set your own fencer profile in Opponents to calculate "
            "a current-form estimate."
        )
    else:
        dashboard_strength_data = (
            calculate_strength_rankings()
        )

        dashboard_form_data = (
            calculate_my_current_form(
                dashboard_strength_data
            )
        )

        displayed_form = False

        for weapon_name in (
            "Épée",
            "Foil",
            "Sabre",
        ):
            form_row = (
                dashboard_form_data[
                    "weapons"
                ][weapon_name]
            )

            if not form_row[
                "has_evidence"
            ]:
                continue

            displayed_form = True

            st.markdown(
                f"**{weapon_name}**"
            )

            col_a, col_b, col_c = (
                st.columns(3)
            )

            with col_a:
                st.metric(
                    "Current form",
                    f"{form_row['current_form_rating']:.0f}",
                    delta=(
                        f"{form_row['form_delta']:+.0f} "
                        "vs competition"
                    ),
                )

            with col_b:
                if form_row[
                    "estimated_rank"
                ]:
                    st.metric(
                        "Estimated rank",
                        (
                            f"#{form_row['estimated_rank']}"
                            f"/{form_row['ranking_pool_size']}"
                        ),
                    )
                else:
                    st.metric(
                        "Estimated rank",
                        "—",
                    )

            with col_c:
                st.metric(
                    "Evidence coverage",
                    f"{form_row['confidence']:.0f}%",
                )

            if form_row[
                "recent_rated_bouts"
            ]:
                st.caption(
                    f"Last {FORM_RECENT_DAYS}d: "
                    f"{form_row['recent_wins']}W–"
                    f"{form_row['recent_losses']}L "
                    f"across {form_row['recent_rated_bouts']} rated "
                    f"training bouts • expected "
                    f"{form_row['recent_expected_points']:.1f} wins • "
                    f"actual {form_row['recent_actual_points']:.1f} • "
                    f"{form_row['recent_over_expected']:+.1f} vs expected"
                )
            else:
                st.caption(
                    "No recent training bouts against competition-rated "
                    "opponents yet. Current form therefore matches the "
                    "competition evidence."
                )

        if not displayed_form:
            st.caption(
                "You need either a competition rating or training bouts "
                "against competition-rated opponents before current form "
                "can be estimated."
            )

        st.caption(
            "Training changes only your private current-form estimate. "
            "It never changes an opponent's competition strength rating."
        )

    st.divider()
    st.subheader("My competition results")

    me = get_me()

    if not me:
        st.info(
            "Set your own fencer profile in Opponents to show "
            "your competition results here."
        )
    else:
        my_comp_entries = (
            supabase
            .table("competition_fencers")
            .select("*")
            .eq("opponent_id", me["id"])
            .execute()
            .data
        )

        competitions_by_id = {
            row["id"]: row
            for row in get_competitions()
        }

        my_comp_rows = []

        for entry in my_comp_entries:
            competition = competitions_by_id.get(
                entry.get("competition_id")
            )

            if competition:
                my_comp_rows.append(
                    (competition, entry)
                )

        my_comp_rows.sort(
            key=lambda item:
                clean_text(item[0].get("competition_date")),
            reverse=True,
        )

        if not my_comp_rows:
            st.caption(
                "No imported competition results are linked "
                "to your profile yet."
            )
        else:
            for competition, entry in my_comp_rows[:5]:
                place_label = (
                    clean_text(entry.get("final_place_label"))
                    or (
                        str(entry["final_place"])
                        if entry.get("final_place") is not None
                        else "—"
                    )
                )

                result_line = f"**{competition['name']}**"

                if competition.get("event_name"):
                    result_line += (
                        f" — {competition['event_name']}"
                    )

                st.write(result_line)

                detail_bits = [
                    clean_text(competition.get("competition_date")),
                    (
                        f"Final: {place_label}"
                        + (
                            f" / {competition['field_size']}"
                            if competition.get("field_size")
                            else ""
                        )
                    ),
                ]

                if entry.get("de_seed"):
                    detail_bits.append(
                        f"DE seed: {entry['de_seed']}"
                    )

                st.caption(
                    " • ".join(
                        bit
                        for bit in detail_bits
                        if bit
                    )
                )

    st.divider()
    st.subheader("Latest bouts")

    for bout in bouts[:5]:
        person = bout.get("opponent")
        opponent = person["name"] if person else "Unknown"

        result = get_result_icon(
            bout["my_score"],
            bout["opponent_score"],
        )

        st.write(
            f"**{result} {bout['my_score']}–{bout['opponent_score']}** "
            f"vs {opponent}"
        )

        if bout.get("notes"):
            st.caption(bout["notes"])


# ============================================================
# CURRENT SESSION
# ============================================================

elif page == "🤺 Current Session":
    active_session = get_active_session()

    if active_session is None:
        st.header("Start fencing")

        with st.form("start_session"):
            session_date = st.date_input("Date", value=date.today())

            session_type = st.selectbox(
                "Session type",
                ["Training", "Lesson", "Competition"],
            )

            weapon = st.selectbox(
                "Weapon",
                ["Épée", "Foil", "Sabre"],
            )

            location = st.text_input("Location")

            col1, col2 = st.columns(2)

            with col1:
                energy_before = st.slider(
                    "Energy",
                    1,
                    10,
                    5,
                )

            with col2:
                confidence_before = st.slider(
                    "Confidence",
                    1,
                    10,
                    5,
                )

            start_session = st.form_submit_button(
                "🤺 START SESSION",
                type="primary",
                use_container_width=True,
            )

        if start_session:
            supabase.table("sessions").insert({
                "session_date": str(session_date),
                "session_type": session_type,
                "weapon": weapon,
                "location": location.strip(),
                "energy_before": energy_before,
                "confidence_before": confidence_before,
            }).execute()

            st.rerun()

    else:
        st.caption(
            f"{active_session['session_type']} • "
            f"{active_session['weapon']} • "
            f"{active_session['session_date']}"
        )

        if active_session.get("location"):
            st.caption(f"📍 {active_session['location']}")

        session_bouts = (
            supabase
            .table("bouts")
            .select("*")
            .eq("session_id", active_session["id"])
            .order("created_at")
            .execute()
            .data
        )

        people = opponent_map()

        wins = losses = 0
        touches_for = touches_against = 0

        for bout in session_bouts:
            touches_for += bout["my_score"]
            touches_against += bout["opponent_score"]

            if bout["my_score"] > bout["opponent_score"]:
                wins += 1
            elif bout["my_score"] < bout["opponent_score"]:
                losses += 1

        st.subheader("Current session")

        col1, col2, col3 = st.columns(3)
        col1.metric("Bouts", len(session_bouts))
        col2.metric("Record", f"{wins}–{losses}")
        col3.metric("Indicator", f"{touches_for - touches_against:+d}")

        # ----------------------------------------------------
        # LIVE OPPONENT-ADJUSTED SESSION PERFORMANCE
        # ----------------------------------------------------

        if normalize_name(
            active_session.get(
                "session_type"
            )
        ) != "competition":
            live_strength_data = (
                calculate_strength_rankings()
            )

            live_form_data = (
                calculate_my_current_form(
                    live_strength_data
                )
            )

            live_weapon = (
                canonical_weapon(
                    active_session.get(
                        "weapon"
                    )
                )
            )

            live_summary = None

            if live_form_data:
                live_summary = (
                    live_form_data[
                        "weapons"
                    ][live_weapon][
                        "by_session"
                    ].get(
                        active_session["id"]
                    )
                )

            if live_summary:
                st.subheader(
                    "Opponent-adjusted performance"
                )

                col_a, col_b, col_c = (
                    st.columns(3)
                )

                with col_a:
                    st.metric(
                        "Rated bouts",
                        live_summary[
                            "rated_bouts"
                        ],
                    )

                with col_b:
                    st.metric(
                        "Actual vs expected",
                        (
                            f"{live_summary['actual_points']:.1f} / "
                            f"{live_summary['expected_points']:.1f}"
                        ),
                        delta=(
                            f"{live_summary['over_expected']:+.1f}"
                        ),
                    )

                with col_c:
                    st.metric(
                        "Form impact",
                        f"{live_summary['form_change']:+.0f}",
                    )

                st.caption(
                    f"{live_summary['label']} • "
                    f"average rated opponent strength "
                    f"{live_summary['average_opponent_rating']:.0f}"
                )

        st.divider()
        st.header("⚡ Log Bout")

        opponents = get_opponents()

        if not opponents:
            st.warning("Add an opponent first.")
        else:
            opponent_lookup = {
                person["name"]: person["id"]
                for person in opponents
            }

            with st.form(
                "quick_bout",
                clear_on_submit=True,
            ):
                opponent_name = st.selectbox(
                    "Opponent",
                    list(opponent_lookup.keys()),
                )

                left, middle, right = st.columns([4, 1, 4])

                with left:
                    my_score = st.number_input(
                        "You",
                        min_value=0,
                        max_value=50,
                        value=5,
                        step=1,
                    )

                with middle:
                    st.markdown(
                        "<h2 style='text-align:center;padding-top:22px;'>–</h2>",
                        unsafe_allow_html=True,
                    )

                with right:
                    opponent_score = st.number_input(
                        "Them",
                        min_value=0,
                        max_value=50,
                        value=3,
                        step=1,
                    )

                feeling = st.slider(
                    "How well did you fence?",
                    1,
                    10,
                    5,
                )

                quick_note = st.text_area(
                    "Quick note",
                    placeholder="Distance good, disengage worked...",
                    height=80,
                )

                with st.expander("Detailed notes"):
                    what_worked = st.text_area("What worked?")
                    what_didnt = st.text_area("What didn't work?")

                save_bout = st.form_submit_button(
                    "SAVE + NEXT BOUT",
                    type="primary",
                    use_container_width=True,
                )

            if save_bout:
                supabase.table("bouts").insert({
                    "session_id": active_session["id"],
                    "opponent_id": opponent_lookup[opponent_name],
                    "my_score": int(my_score),
                    "opponent_score": int(opponent_score),
                    "feeling": int(feeling),
                    "what_worked": what_worked,
                    "what_didnt": what_didnt,
                    "notes": quick_note,
                }).execute()

                st.toast(
                    f"Saved {my_score}–{opponent_score} vs {opponent_name}",
                    icon="🤺",
                )

                st.rerun()

        if session_bouts:
            st.divider()
            st.subheader("This session")

            for bout in reversed(session_bouts):
                person = people.get(bout["opponent_id"])
                opponent = person["name"] if person else "Unknown"

                result = get_result_icon(
                    bout["my_score"],
                    bout["opponent_score"],
                )

                st.write(
                    f"**{result} {bout['my_score']}–{bout['opponent_score']}** "
                    f"vs {opponent}"
                )

                if bout.get("notes"):
                    st.caption(bout["notes"])

        st.divider()

        with st.expander("🏁 Finish session"):
            with st.form("finish_session"):
                overall_rating = st.slider(
                    "Overall session",
                    1,
                    10,
                    5,
                )

                what_i_learned = st.text_area("What did you learn?")
                what_to_work_on = st.text_area("What should you work on?")
                session_notes = st.text_area(
                    "General session diary",
                    height=120,
                )

                end_session = st.form_submit_button(
                    "END SESSION",
                    use_container_width=True,
                )

            if end_session:
                supabase.table("sessions").update({
                    "overall_rating": overall_rating,
                    "what_i_learned": what_i_learned,
                    "what_to_work_on": what_to_work_on,
                    "session_notes": session_notes,
                    "ended_at": datetime.now(timezone.utc).isoformat(),
                }).eq(
                    "id",
                    active_session["id"],
                ).execute()

                st.success("Session saved!")
                st.rerun()


# ============================================================
# OPPONENTS
# ============================================================

elif page == "👤 Opponents":
    st.header("Opponents")

    # --------------------------------------------------------
    # ADD OPPONENT
    # --------------------------------------------------------

    with st.expander("➕ Add opponent"):
        with st.form(
            "add_opponent",
            clear_on_submit=True,
        ):
            name = st.text_input("Name")
            club = st.text_input("Club")
            region = st.text_input("Region / state")

            handedness = st.selectbox(
                "Handedness",
                ["Unknown", "Right", "Left"],
            )

            weapon = st.selectbox(
                "Weapon",
                ["Épée", "Foil", "Sabre"],
            )

            notes = st.text_area("Opponent notes")

            add_opponent = st.form_submit_button(
                "Add opponent",
                type="primary",
                use_container_width=True,
            )

        if add_opponent:
            if not name.strip():
                st.error("Enter a name.")
            else:
                try:
                    supabase.table("opponents").insert({
                        "name": name.strip(),
                        "club": club.strip() or None,
                        "region": region.strip() or None,
                        "handedness": handedness,
                        "weapon": weapon,
                        "notes": notes,
                    }).execute()

                    st.success(f"{name.strip()} added!")
                    st.rerun()

                except Exception as e:
                    st.error(f"Couldn't add opponent: {e}")

    opponents = get_opponents()

    if not opponents:
        st.info("No opponents yet.")

    else:
        opponent_names = [
            person["name"]
            for person in opponents
        ]

        selected_name = st.selectbox(
            "View opponent",
            opponent_names,
        )

        selected = next(
            person
            for person in opponents
            if person["name"] == selected_name
        )

        selected_id = selected["id"]
        current_me = get_me()

        st.divider()
        st.header(selected["name"])

        # ----------------------------------------------------
        # IDENTIFY USER PROFILE
        # ----------------------------------------------------

        if selected.get("is_me"):
            st.success("⭐ This is your fencer profile.")
        else:
            if current_me:
                st.caption(
                    f"Your current profile: {current_me['name']}"
                )

            if st.button(
                "⭐ Set as me",
                type="primary",
                use_container_width=True,
            ):
                supabase.table("opponents").update({
                    "is_me": False
                }).eq(
                    "is_me",
                    True
                ).execute()

                supabase.table("opponents").update({
                    "is_me": True
                }).eq(
                    "id",
                    selected_id
                ).execute()

                st.success(
                    f"{selected['name']} is now your fencer profile."
                )
                st.rerun()

        details = [
            clean_text(selected.get("club")),
            clean_text(selected.get("region")),
            clean_text(selected.get("handedness")),
            clean_text(selected.get("weapon")),
        ]
        details = [x for x in details if x]

        if details:
            st.caption(" • ".join(details))

        with st.expander("Edit region / state"):
            with st.form(f"edit_region_{selected_id}"):
                edited_region = st.text_input(
                    "Region / state", value=clean_text(selected.get("region")),
                    help="For example: ACT, NSW, VIC, QLD. This controls regional ranking filters.",
                )
                save_region = st.form_submit_button("Save region")
            if save_region:
                try:
                    supabase.table("opponents").update({
                        "region": edited_region.strip() or None
                    }).eq("id", selected_id).execute()
                    st.success("Region saved.")
                    st.rerun()
                except Exception:
                    st.error("Could not save the region. Please try again.")

        if selected.get("notes"):
            st.write("**Opponent notes**")
            st.write(selected["notes"])

        st.subheader("Current competitive strength")

        selected_strength_data = (
            calculate_strength_rankings()
        )

        selected_strength_rows = []

        for weapon_name in (
            "Épée",
            "Foil",
            "Sabre",
        ):
            row = (
                selected_strength_data[
                    weapon_name
                ]["by_id"].get(
                    selected_id
                )
            )

            if row:
                selected_strength_rows.append(
                    (
                        weapon_name,
                        row,
                    )
                )

        if not selected_strength_rows:
            st.caption(
                "No imported competition bouts for this fencer yet."
            )
        else:
            for weapon_name, row in selected_strength_rows:
                col1, col2, col3 = st.columns(3)

                with col1:
                    st.metric(
                        f"{weapon_name} rank",
                        f"#{row['rank']}",
                    )

                with col2:
                    st.metric(
                        "Strength",
                        f"{row['rating']:.0f}",
                        delta=(
                            f"{row['last_comp_change']:+.0f} "
                            "last rated day"
                        ),
                    )

                with col3:
                    st.metric(
                        "Evidence coverage",
                        f"{row['confidence']:.0f}%",
                    )

                st.caption(
                    f"Recent {STRENGTH_RECENT_FORM_DAYS}d: "
                    f"{row['recent_wins']}W–"
                    f"{row['recent_losses']}L • "
                    f"Lifetime {row['wins']}W–"
                    f"{row['losses']}L • "
                    f"{row['status']}"
                )

        # ----------------------------------------------------
        # CURRENT FORM / MATCHUP ESTIMATE
        # ----------------------------------------------------

        opponent_form_data = (
            calculate_my_current_form(
                selected_strength_data
            )
            if current_me
            else None
        )

        if (
            current_me
            and selected_id
            == current_me["id"]
            and opponent_form_data
        ):
            st.subheader(
                "Current form estimate"
            )

            for weapon_name in (
                "Épée",
                "Foil",
                "Sabre",
            ):
                form_row = (
                    opponent_form_data[
                        "weapons"
                    ][weapon_name]
                )

                if not form_row[
                    "has_evidence"
                ]:
                    continue

                col1, col2, col3 = (
                    st.columns(3)
                )

                with col1:
                    st.metric(
                        f"{weapon_name} form",
                        f"{form_row['current_form_rating']:.0f}",
                        delta=(
                            f"{form_row['form_delta']:+.0f} "
                            "vs competition"
                        ),
                    )

                with col2:
                    if form_row[
                        "estimated_rank"
                    ]:
                        st.metric(
                            "Estimated rank",
                            (
                                f"#{form_row['estimated_rank']}"
                                f"/{form_row['ranking_pool_size']}"
                            ),
                        )

                with col3:
                    st.metric(
                        "Evidence coverage",
                        f"{form_row['confidence']:.0f}%",
                    )

        elif (
            current_me
            and selected_id
            != current_me["id"]
            and opponent_form_data
        ):
            matchup_rows = []

            for weapon_name, opponent_rating_row in (
                selected_strength_rows
            ):
                my_form_row = (
                    opponent_form_data[
                        "weapons"
                    ][weapon_name]
                )

                if not my_form_row[
                    "has_evidence"
                ]:
                    continue

                chance = expected_score(
                    my_form_row[
                        "current_form_rating"
                    ],
                    opponent_rating_row[
                        "rating"
                    ],
                )

                matchup_rows.append(
                    (
                        weapon_name,
                        chance,
                        my_form_row,
                        opponent_rating_row,
                    )
                )

            if matchup_rows:
                st.subheader(
                    "Your current matchup estimate"
                )

                for (
                    weapon_name,
                    chance,
                    my_form_row,
                    opponent_rating_row,
                ) in matchup_rows:
                    st.write(
                        f"**{weapon_name}: {chance:.0%} expected win chance**"
                    )

                    st.caption(
                        f"Your current form "
                        f"{my_form_row['current_form_rating']:.0f} vs "
                        f"{selected['name']} competition strength "
                        f"{opponent_rating_row['rating']:.0f}"
                    )

        # ----------------------------------------------------
        # LOAD THIS FENCER'S COMPETITION DATA
        # ----------------------------------------------------

        all_competitions = get_competitions()

        competitions_by_id = {
            competition["id"]: competition
            for competition in all_competitions
        }

        competition_entries = (
            supabase
            .table("competition_fencers")
            .select("*")
            .eq("opponent_id", selected_id)
            .execute()
            .data
        )

        competition_bouts = (
            supabase
            .table("competition_bouts")
            .select("*")
            .or_(
                f"fencer_a_id.eq.{selected_id},"
                f"fencer_b_id.eq.{selected_id}"
            )
            .order("id")
            .execute()
            .data
        )

        competition_bouts = dedupe_competition_bout_rows(
            competition_bouts
        )

        people_by_id = opponent_map()

        # ----------------------------------------------------
        # HEAD-TO-HEAD AGAINST YOU
        # ----------------------------------------------------

        st.divider()
        st.subheader("Head-to-head vs you")

        if not current_me:
            st.info(
                "Set one opponent profile as ⭐ Me first. "
                "Then competition head-to-head results can be calculated."
            )

        elif selected_id == current_me["id"]:
            st.caption(
                "This is your own profile, so head-to-head is not applicable."
            )

        else:
            my_id = current_me["id"]

            # Diary/session bouts already represent you vs the selected opponent.
            diary_bouts = (
                supabase
                .table("bouts")
                .select("*")
                .eq("opponent_id", selected_id)
                .order("created_at", desc=True)
                .execute()
                .data
            )

            diary_h2h = []

            for bout in diary_bouts:
                diary_h2h.append({
                    "source": "Diary",
                    "date": clean_text(bout.get("created_at"))[:10],
                    "competition": "",
                    "stage": "Session",
                    "my_score": bout["my_score"],
                    "their_score": bout["opponent_score"],
                    "notes": clean_text(bout.get("notes")),
                })

            # Imported competition bouts involving both you and this opponent.
            competition_h2h = []

            for bout in competition_bouts:
                a_id = bout.get("fencer_a_id")
                b_id = bout.get("fencer_b_id")

                ids = {a_id, b_id}

                if ids != {my_id, selected_id}:
                    continue

                if a_id == my_id:
                    my_score = bout["score_a"]
                    their_score = bout["score_b"]
                else:
                    my_score = bout["score_b"]
                    their_score = bout["score_a"]

                competition = competitions_by_id.get(
                    bout.get("competition_id"),
                    {},
                )

                stage = clean_text(bout.get("stage"))

                if stage == "Poule":
                    stage_label = (
                        f"Poule {clean_int(bout.get('poule_number')) or ''}"
                    ).strip()
                else:
                    stage_label = (
                        clean_text(bout.get("round_name"))
                        or stage
                        or "Competition"
                    )

                competition_h2h.append({
                    "source": "Competition",
                    "date": clean_text(
                        competition.get("competition_date")
                    ),
                    "competition": clean_text(
                        competition.get("name")
                    ),
                    "stage": stage_label,
                    "my_score": my_score,
                    "their_score": their_score,
                    "notes": "",
                })

            combined_h2h = diary_h2h + competition_h2h

            def record_summary(rows):
                wins = 0
                losses = 0
                draws = 0
                margin_total = 0

                for row in rows:
                    margin = (
                        row["my_score"]
                        - row["their_score"]
                    )

                    margin_total += margin

                    if margin > 0:
                        wins += 1
                    elif margin < 0:
                        losses += 1
                    else:
                        draws += 1

                count = len(rows)

                return {
                    "wins": wins,
                    "losses": losses,
                    "draws": draws,
                    "count": count,
                    "win_rate": (
                        wins / count * 100
                        if count
                        else 0
                    ),
                    "avg_margin": (
                        margin_total / count
                        if count
                        else 0
                    ),
                }

            diary_stats = record_summary(diary_h2h)
            competition_stats = record_summary(competition_h2h)
            overall_stats = record_summary(combined_h2h)

            col1, col2, col3 = st.columns(3)

            with col1:
                st.metric(
                    "Overall",
                    (
                        f"{overall_stats['wins']}W–"
                        f"{overall_stats['losses']}L"
                    ),
                )

            with col2:
                st.metric(
                    "Diary",
                    (
                        f"{diary_stats['wins']}W–"
                        f"{diary_stats['losses']}L"
                    ),
                )

            with col3:
                st.metric(
                    "Competition",
                    (
                        f"{competition_stats['wins']}W–"
                        f"{competition_stats['losses']}L"
                    ),
                )

            col4, col5 = st.columns(2)

            with col4:
                st.metric(
                    "Overall win rate",
                    f"{overall_stats['win_rate']:.0f}%"
                )

            with col5:
                st.metric(
                    "Overall avg margin",
                    f"{overall_stats['avg_margin']:+.2f}"
                )

            if not combined_h2h:
                st.info(
                    "No diary or imported competition bouts "
                    "against this fencer yet."
                )

            else:
                st.subheader("Recent head-to-head bouts")

                combined_h2h.sort(
                    key=lambda row: row["date"],
                    reverse=True,
                )

                for row in combined_h2h[:15]:
                    result = get_result_icon(
                        row["my_score"],
                        row["their_score"],
                    )

                    line = (
                        f"**{result} "
                        f"{row['my_score']}–"
                        f"{row['their_score']}**"
                    )

                    if row["source"] == "Competition":
                        line += (
                            f" • {row['competition']}"
                            f" • {row['stage']}"
                        )
                    else:
                        line += " • Diary/session"

                    st.write(line)

                    if row["date"]:
                        st.caption(row["date"])

                    if row["notes"]:
                        st.caption(row["notes"])

        # ----------------------------------------------------
        # COMPLETE COMPETITION HISTORY FOR THIS FENCER
        # ----------------------------------------------------

        st.divider()
        st.subheader("Competition history")

        entries_by_competition = {
            row["competition_id"]: row
            for row in competition_entries
        }

        bouts_by_competition = {}

        for bout in competition_bouts:
            competition_id = bout.get("competition_id")

            if competition_id not in bouts_by_competition:
                bouts_by_competition[competition_id] = []

            bouts_by_competition[competition_id].append(bout)

        competition_ids = set(entries_by_competition.keys())
        competition_ids.update(bouts_by_competition.keys())

        competition_history = []

        for competition_id in competition_ids:
            competition = competitions_by_id.get(competition_id)

            if not competition:
                continue

            competition_history.append(
                (
                    competition,
                    entries_by_competition.get(competition_id),
                    bouts_by_competition.get(competition_id, []),
                )
            )

        competition_history.sort(
            key=lambda item: clean_text(
                item[0].get("competition_date")
            ),
            reverse=True,
        )

        if not competition_history:
            st.info(
                "No imported competition history for this fencer yet."
            )

        else:
            for competition, entry, comp_bouts in competition_history:
                date_label = clean_text(
                    competition.get("competition_date")
                )

                event_name = clean_text(
                    competition.get("event_name")
                )

                final_place_label = ""

                if entry:
                    final_place_label = (
                        clean_text(
                            entry.get("final_place_label")
                        )
                        or (
                            str(entry["final_place"])
                            if entry.get("final_place") is not None
                            else ""
                        )
                    )

                title = (
                    f"{date_label} • {competition['name']}"
                )

                if final_place_label:
                    title += f" • #{final_place_label}"

                with st.expander(title):
                    if event_name:
                        st.write(f"**{event_name}**")

                    comp_details = [
                        clean_text(competition.get("weapon")),
                        clean_text(competition.get("level")),
                        clean_text(competition.get("location")),
                    ]
                    comp_details = [
                        x
                        for x in comp_details
                        if x
                    ]

                    if comp_details:
                        st.caption(
                            " • ".join(comp_details)
                        )

                    if entry:
                        placement_bits = []

                        if entry.get("initial_seed"):
                            placement_bits.append(
                                f"Initial seed: {entry['initial_seed']}"
                            )

                        if entry.get("de_seed"):
                            placement_bits.append(
                                f"DE seed: {entry['de_seed']}"
                            )

                        if final_place_label:
                            field_size = competition.get("field_size")

                            final_text = (
                                f"Final: {final_place_label}"
                            )

                            if field_size:
                                final_text += f" / {field_size}"

                            placement_bits.append(final_text)

                        if placement_bits:
                            st.write(
                                " • ".join(placement_bits)
                            )

                    # Orient every bout from the selected fencer's perspective.
                    oriented_bouts = []

                    for bout in comp_bouts:
                        if bout.get("fencer_a_id") == selected_id:
                            selected_score = bout["score_a"]
                            opponent_score = bout["score_b"]
                            opponent_id = bout.get("fencer_b_id")
                        else:
                            selected_score = bout["score_b"]
                            opponent_score = bout["score_a"]
                            opponent_id = bout.get("fencer_a_id")

                        opponent = people_by_id.get(opponent_id)
                        opponent_name = (
                            opponent["name"]
                            if opponent
                            else "Unknown"
                        )

                        stage = clean_text(bout.get("stage"))

                        if stage == "Poule":
                            stage_label = (
                                f"Poule "
                                f"{clean_int(bout.get('poule_number')) or ''}"
                            ).strip()
                            sort_stage = 0
                        else:
                            stage_label = (
                                clean_text(bout.get("round_name"))
                                or "DE"
                            )
                            sort_stage = 1

                        oriented_bouts.append({
                            "stage": stage,
                            "stage_label": stage_label,
                            "sort_stage": sort_stage,
                            "opponent": opponent_name,
                            "selected_score": selected_score,
                            "opponent_score": opponent_score,
                        })

                    poule_rows = [
                        row
                        for row in oriented_bouts
                        if row["stage"] == "Poule"
                    ]

                    de_rows = [
                        row
                        for row in oriented_bouts
                        if row["stage"] == "DE"
                    ]

                    if poule_rows:
                        poule_wins = sum(
                            1
                            for row in poule_rows
                            if (
                                row["selected_score"]
                                >
                                row["opponent_score"]
                            )
                        )

                        poule_losses = sum(
                            1
                            for row in poule_rows
                            if (
                                row["selected_score"]
                                <
                                row["opponent_score"]
                            )
                        )

                        st.markdown(
                            f"**Poules — "
                            f"{poule_wins}W–{poule_losses}L**"
                        )

                        for row in poule_rows:
                            result = get_result_icon(
                                row["selected_score"],
                                row["opponent_score"],
                            )

                            st.write(
                                f"{result} "
                                f"**{row['selected_score']}–"
                                f"{row['opponent_score']}** "
                                f"vs {row['opponent']} "
                                f"• {row['stage_label']}"
                            )

                    if de_rows:
                        st.markdown("**Direct elimination**")

                        for row in de_rows:
                            result = get_result_icon(
                                row["selected_score"],
                                row["opponent_score"],
                            )

                            st.write(
                                f"{result} "
                                f"**{row['selected_score']}–"
                                f"{row['opponent_score']}** "
                                f"vs {row['opponent']} "
                                f"• {row['stage_label']}"
                            )

                    if not oriented_bouts:
                        st.caption(
                            "No scored bouts imported for this competition."
                        )


# ============================================================
# COMPETITIONS
# ============================================================

elif page == "🏆 Competitions":
    st.header("Competitions")

    import_tab, manage_tab = st.tabs(
        ["📥 Import results", "🏆 Manage competitions"]
    )

    # --------------------------------------------------------
    # IMPORT TAB
    # --------------------------------------------------------

    with import_tab:
        st.subheader("Import competition results")

        st.caption(
            "Upload a CSV in the Fencing Diary import format. "
            "The importer will match existing fencers, create new ones, "
            "add seeds/final placings, and import poule and DE bouts."
        )

        uploaded_file = st.file_uploader(
            "Competition CSV",
            type=["csv"],
            key="competition_import_file",
        )

        if uploaded_file is not None:
            try:
                import_df = pd.read_csv(uploaded_file)
            except Exception as e:
                st.error(f"Could not read CSV: {e}")
                import_df = None

            if import_df is not None:
                errors = validate_import(import_df)

                if errors:
                    for error in errors:
                        st.error(error)
                else:
                    comp, imported_fencers, imported_bouts = parse_import(import_df)

                    st.success("Import file recognised.")

                    title = comp["name"]

                    if comp.get("event_name"):
                        title += f" — {comp['event_name']}"

                    st.markdown(f"### {title}")
                    st.write(
                        f"**Date:** {comp['competition_date']}  \n"
                        f"**Weapon:** {comp['weapon']}  \n"
                        f"**Event identity preview:** `{competition_event_key(comp['name'], comp['competition_date'], comp['weapon'], comp['event_name'])}`  \n"
                        f"**Location:** {comp['location'] or '—'}  \n"
                        f"**Field size:** {comp['field_size'] or len(imported_fencers)}"
                    )

                    poule_count = sum(
                        1
                        for bout in imported_bouts
                        if normalize_name(bout["stage"]) == "poule"
                    )

                    de_count = sum(
                        1
                        for bout in imported_bouts
                        if normalize_name(bout["stage"]) == "de"
                    )

                    col1, col2, col3 = st.columns(3)
                    col1.metric("Fencers", len(imported_fencers))
                    col2.metric("Poule bouts", poule_count)
                    col3.metric("DE bouts", de_count)

                    existing_comp = find_existing_competition(comp)

                    if existing_comp:
                        st.info(
                            "This competition already exists. "
                            "Importing again will update fencer results and "
                            "skip competition bouts already stored."
                        )

                    st.divider()
                    st.subheader("Fencer matching")

                    existing_opponents = get_opponents()
                    existing_names = [
                        row["name"]
                        for row in existing_opponents
                    ]

                    name_choices = {}
                    unmatched_count = 0

                    for i, fencer in enumerate(imported_fencers):
                        exact = find_exact_opponent(
                            fencer,
                            existing_opponents,
                        )

                        if exact:
                            st.write(
                                f"✅ **{fencer['name']}** → {exact['name']}"
                            )
                        else:
                            unmatched_count += 1

                            choice = st.selectbox(
                                f"{fencer['name']} "
                                f"({fencer['club'] or 'No club'})",
                                ["➕ Create new fencer"] + existing_names,
                                key=f"import_match_{i}",
                            )

                            name_choices[i] = choice

                    if unmatched_count:
                        st.caption(
                            f"{unmatched_count} imported fencer(s) need a decision. "
                            "Leave them on 'Create new fencer' unless an existing "
                            "profile is the same person."
                        )
                    else:
                        st.caption(
                            "All imported fencers matched existing profiles."
                        )

                    st.divider()

                    with st.expander("Preview fencers"):
                        preview_fencers = pd.DataFrame(imported_fencers)
                        st.dataframe(
                            preview_fencers[
                                [
                                    "name",
                                    "club",
                                    "region",
                                    "initial_seed",
                                    "de_seed",
                                    "final_place_label",
                                ]
                            ],
                            use_container_width=True,
                            hide_index=True,
                        )

                    with st.expander("Preview bouts"):
                        preview_bouts = pd.DataFrame(imported_bouts)
                        st.dataframe(
                            preview_bouts,
                            use_container_width=True,
                            hide_index=True,
                        )

                    if st.button(
                        "IMPORT COMPETITION",
                        type="primary",
                        use_container_width=True,
                    ):
                        try:
                            result = import_competition_data(
                                comp,
                                imported_fencers,
                                imported_bouts,
                                name_choices,
                            )

                            st.success(
                                "Competition imported successfully."
                            )

                            if result["competition_created"]:
                                st.write("✅ Competition created")
                            else:
                                st.write("✅ Existing competition updated")

                            st.write(
                                f"✅ {result['new_fencers']} new fencer profile(s) created"
                            )
                            st.write(
                                f"✅ {result['competition_fencer_adds']} fencer(s) "
                                f"added to the competition"
                            )
                            st.write(
                                f"✅ {result['competition_fencer_updates']} competition "
                                f"fencer record(s) updated"
                            )
                            st.write(
                                f"✅ {result['added_bouts']} new bout(s) imported"
                            )

                            if result["skipped_bouts"]:
                                st.write(
                                    f"↪️ {result['skipped_bouts']} duplicate bout(s) skipped"
                                )

                            st.rerun()

                        except Exception as e:
                            st.error(f"Import failed: {e}")

    # --------------------------------------------------------
    # MANAGE TAB
    # --------------------------------------------------------

    with manage_tab:
        with st.expander("➕ Create competition manually"):
            with st.form(
                "create_competition",
                clear_on_submit=True,
            ):
                competition_name = st.text_input(
                    "Competition name"
                )

                event_name = st.text_input(
                    "Event name",
                    placeholder="e.g. Open/Veteran Men's Epee",
                )

                competition_date = st.date_input(
                    "Competition date",
                    value=date.today(),
                )

                weapon = st.selectbox(
                    "Weapon",
                    ["Épée", "Foil", "Sabre"],
                    key="manual_comp_weapon",
                )

                location = st.text_input("Location")

                level = st.selectbox(
                    "Level",
                    [
                        "",
                        "Novice",
                        "Age Group",
                        "Club",
                        "Open",
                        "State",
                        "National",
                        "International",
                    ],
                )

                field_size = st.number_input(
                    "Field size",
                    min_value=1,
                    value=20,
                    step=1,
                )

                create = st.form_submit_button(
                    "Create competition",
                    type="primary",
                    use_container_width=True,
                )

            if create:
                if not competition_name.strip():
                    st.error("Enter a competition name.")
                elif not event_name.strip():
                    st.error(
                        "Enter an event name so separate events cannot be merged."
                    )
                else:
                    supabase.table("competitions").insert({
                        "name": competition_name.strip(),
                        "event_name": event_name.strip() or None,
                        "competition_date": str(competition_date),
                        "weapon": weapon,
                        "location": location.strip() or None,
                        "level": level or None,
                        "field_size": int(field_size),
                    }).execute()

                    st.success("Competition created!")
                    st.rerun()

        competitions = get_competitions()

        if not competitions:
            st.info("No competitions yet.")
        else:
            competition_lookup = {}

            for competition in competitions:
                label = (
                    f"{competition['competition_date']} • "
                    f"{competition['name']}"
                )

                if competition.get("event_name"):
                    label += f" • {competition['event_name']}"

                label += f" • Event #{competition['id']}"

                competition_lookup[label] = competition

            selected_label = st.selectbox(
                "Select competition",
                list(competition_lookup.keys()),
            )

            competition = competition_lookup[selected_label]
            competition_id = competition["id"]

            st.divider()

            st.header(competition["name"])

            if competition.get("event_name"):
                st.subheader(competition["event_name"])

            details = [
                clean_text(competition.get("competition_date")),
                clean_text(competition.get("weapon")),
                clean_text(competition.get("level")),
                clean_text(competition.get("location")),
            ]
            details = [x for x in details if x]

            if details:
                st.caption(" • ".join(details))

            competition_fencers = get_competition_fencers(
                competition_id
            )

            competition_bouts = get_competition_bouts(
                competition_id
            )

            col1, col2, col3 = st.columns(3)
            col1.metric("Fencers", len(competition_fencers))
            col2.metric(
                "Poule bouts",
                sum(
                    1
                    for b in competition_bouts
                    if normalize_name(b.get("stage")) == "poule"
                ),
            )
            col3.metric(
                "DE bouts",
                sum(
                    1
                    for b in competition_bouts
                    if normalize_name(b.get("stage")) == "de"
                ),
            )

            # ------------------------------------------------
            # MANUAL FENCER MANAGEMENT
            # ------------------------------------------------

            with st.expander("➕ Add fencer / edit placing"):
                current_ids = {
                    row["opponent_id"]
                    for row in competition_fencers
                }

                all_opponents = get_opponents()

                available = [
                    person
                    for person in all_opponents
                    if person["id"] not in current_ids
                ]

                st.markdown("**Add existing fencer**")

                if available:
                    available_lookup = {
                        person["name"]: person["id"]
                        for person in available
                    }

                    existing_name = st.selectbox(
                        "Existing fencer",
                        list(available_lookup.keys()),
                        key="manual_add_existing_comp_fencer",
                    )

                    if st.button(
                        "Add existing fencer",
                        key="manual_add_existing_comp_fencer_button",
                    ):
                        supabase.table("competition_fencers").insert({
                            "competition_id": competition_id,
                            "opponent_id": available_lookup[existing_name],
                        }).execute()

                        st.success(f"{existing_name} added.")
                        st.rerun()
                else:
                    st.caption("All existing fencers are already in this competition.")

                st.markdown("**Create new fencer**")

                with st.form(
                    "manual_new_comp_fencer",
                    clear_on_submit=True,
                ):
                    new_name = st.text_input("Name")
                    new_club = st.text_input("Club")
                    new_region = st.text_input("Region / state")

                    create_and_add = st.form_submit_button(
                        "Create + add to competition"
                    )

                if create_and_add:
                    if not new_name.strip():
                        st.error("Enter a name.")
                    else:
                        result = (
                            supabase
                            .table("opponents")
                            .insert({
                                "name": new_name.strip(),
                                "club": new_club.strip() or None,
                                "region": new_region.strip() or None,
                                "handedness": "Unknown",
                                "weapon": competition["weapon"],
                            })
                            .execute()
                        )

                        new_id = result.data[0]["id"]

                        supabase.table("competition_fencers").insert({
                            "competition_id": competition_id,
                            "opponent_id": new_id,
                        }).execute()

                        st.success(f"{new_name.strip()} created and added.")
                        st.rerun()

                competition_fencers = get_competition_fencers(
                    competition_id
                )

                if competition_fencers:
                    st.divider()
                    st.markdown("**Edit seeds / final placing**")

                    editable_lookup = {
                        row["person"]["name"]: row
                        for row in competition_fencers
                        if row.get("person")
                    }

                    edit_name = st.selectbox(
                        "Fencer to edit",
                        list(editable_lookup.keys()),
                        key="edit_comp_fencer_result",
                    )

                    edit_row = editable_lookup[edit_name]

                    with st.form("edit_comp_fencer_form"):
                        initial_seed = st.number_input(
                            "Initial seed",
                            min_value=0,
                            value=int(edit_row.get("initial_seed") or 0),
                            step=1,
                        )

                        de_seed = st.number_input(
                            "DE seed",
                            min_value=0,
                            value=int(edit_row.get("de_seed") or edit_row.get("seed") or 0),
                            step=1,
                        )

                        final_place = st.number_input(
                            "Final place",
                            min_value=0,
                            value=int(edit_row.get("final_place") or 0),
                            step=1,
                        )

                        final_place_label = st.text_input(
                            "Final place label",
                            value=clean_text(edit_row.get("final_place_label")),
                            placeholder="e.g. 3T",
                        )

                        save_fencer_result = st.form_submit_button(
                            "Save fencer result"
                        )

                    if save_fencer_result:
                        supabase.table("competition_fencers").update({
                            "initial_seed": int(initial_seed) if initial_seed else None,
                            "de_seed": int(de_seed) if de_seed else None,
                            "seed": int(de_seed) if de_seed else None,
                            "final_place": int(final_place) if final_place else None,
                            "final_place_label": (
                                final_place_label.strip()
                                if final_place_label.strip()
                                else (
                                    str(int(final_place))
                                    if final_place
                                    else None
                                )
                            ),
                        }).eq(
                            "id",
                            edit_row["id"],
                        ).execute()

                        st.success("Fencer result updated.")
                        st.rerun()

            competition_fencers = get_competition_fencers(
                competition_id
            )

            st.divider()
            st.subheader("Fencers")

            ranked_rows = sorted(
                competition_fencers,
                key=lambda row: (
                    row.get("final_place")
                    if row.get("final_place") is not None
                    else 999999,
                    row.get("de_seed")
                    if row.get("de_seed") is not None
                    else 999999,
                ),
            )

            for row in ranked_rows:
                person = row.get("person")
                if not person:
                    continue

                display_name = person["name"]

                if person.get("is_me"):
                    display_name += " ⭐ You"

                pieces = [f"**{display_name}**"]

                if row.get("initial_seed"):
                    pieces.append(f"Initial seed {row['initial_seed']}")

                if row.get("de_seed"):
                    pieces.append(f"DE seed {row['de_seed']}")

                if row.get("final_place_label"):
                    pieces.append(f"Final {row['final_place_label']}")
                elif row.get("final_place"):
                    pieces.append(f"Final {row['final_place']}")

                st.write(" • ".join(pieces))

            st.divider()
            st.subheader("Poule results")

            poule_bouts = [
                b
                for b in competition_bouts
                if normalize_name(b.get("stage")) == "poule"
            ]

            poules = {}

            for bout in poule_bouts:
                number = bout.get("poule_number") or 0
                poules.setdefault(number, []).append(bout)

            if not poules:
                st.caption("No poule bouts entered.")
            else:
                for poule_number in sorted(poules):
                    st.markdown(f"**Poule {poule_number}**")

                    for bout in poules[poule_number]:
                        a = bout.get("fencer_a")
                        b = bout.get("fencer_b")

                        a_name = a["name"] if a else "Unknown"
                        b_name = b["name"] if b else "Unknown"

                        st.write(
                            f"{a_name} "
                            f"**{bout['score_a']}–{bout['score_b']}** "
                            f"{b_name}"
                        )

            st.divider()
            st.subheader("Direct elimination")

            de_bouts = [
                b
                for b in competition_bouts
                if normalize_name(b.get("stage")) == "de"
            ]

            round_order = [
                "T512",
                "T256",
                "T128",
                "T64",
                "T32",
                "T16",
                "T8",
                "QF",
                "SF",
                "Final",
            ]

            shown_ids = set()

            for round_name in round_order:
                rows = [
                    b
                    for b in de_bouts
                    if clean_text(b.get("round_name")) == round_name
                ]

                if not rows:
                    continue

                st.markdown(f"**{round_name}**")

                for bout in rows:
                    shown_ids.add(bout["id"])

                    a = bout.get("fencer_a")
                    b = bout.get("fencer_b")

                    a_name = a["name"] if a else "Unknown"
                    b_name = b["name"] if b else "Unknown"

                    st.write(
                        f"{a_name} "
                        f"**{bout['score_a']}–{bout['score_b']}** "
                        f"{b_name}"
                    )

            other_de = [
                b
                for b in de_bouts
                if b["id"] not in shown_ids
            ]

            if other_de:
                st.markdown("**Other DE rounds**")
                for bout in other_de:
                    a = bout.get("fencer_a")
                    b = bout.get("fencer_b")

                    a_name = a["name"] if a else "Unknown"
                    b_name = b["name"] if b else "Unknown"

                    st.write(
                        f"{clean_text(bout.get('round_name')) or 'DE'}: "
                        f"{a_name} "
                        f"**{bout['score_a']}–{bout['score_b']}** "
                        f"{b_name}"
                    )

            if not de_bouts:
                st.caption("No DE bouts entered.")

            st.divider()
            st.subheader("Final results")

            placed = [
                row
                for row in competition_fencers
                if row.get("final_place") is not None
            ]

            placed.sort(
                key=lambda row: (
                    row["final_place"],
                    row.get("person", {}).get("name", ""),
                )
            )

            if not placed:
                st.caption("No final placings entered.")
            else:
                for row in placed:
                    person = row.get("person")
                    if not person:
                        continue

                    place_label = (
                        row.get("final_place_label")
                        or str(row["final_place"])
                    )

                    display_name = person["name"]

                    if person.get("is_me"):
                        display_name += " ⭐ You"

                    st.write(
                        f"**{place_label}.** {display_name}"
                    )

            # ------------------------------------------------
            # MANUAL ADD BOUT FALLBACK
            # ------------------------------------------------

            st.divider()

            with st.expander("Manual result entry"):
                if len(competition_fencers) < 2:
                    st.info("Add/import at least two fencers first.")
                else:
                    fencer_name_to_id = {
                        row["person"]["name"]: row["opponent_id"]
                        for row in competition_fencers
                        if row.get("person")
                    }

                    fencer_names = list(fencer_name_to_id.keys())

                    with st.form(
                        "manual_comp_bout",
                        clear_on_submit=True,
                    ):
                        stage = st.selectbox(
                            "Stage",
                            ["Poule", "DE"],
                        )

                        poule_number = st.number_input(
                            "Poule number (use 0 for DE)",
                            min_value=0,
                            value=1,
                            step=1,
                        )

                        round_name = st.text_input(
                            "DE round",
                            placeholder="e.g. T16, T8, SF, Final",
                        )

                        fencer_a = st.selectbox(
                            "Fencer A",
                            fencer_names,
                            key="manual_result_a",
                        )

                        fencer_b = st.selectbox(
                            "Fencer B",
                            fencer_names,
                            index=1 if len(fencer_names) > 1 else 0,
                            key="manual_result_b",
                        )

                        score_a = st.number_input(
                            "Score A",
                            min_value=0,
                            max_value=50,
                            value=5,
                            step=1,
                        )

                        score_b = st.number_input(
                            "Score B",
                            min_value=0,
                            max_value=50,
                            value=3,
                            step=1,
                        )

                        save_manual_result = st.form_submit_button(
                            "Save result",
                            type="primary",
                        )

                    if save_manual_result:
                        if fencer_a == fencer_b:
                            st.error("Choose two different fencers.")
                        else:
                            supabase.table("competition_bouts").insert({
                                "competition_id": competition_id,
                                "fencer_a_id": fencer_name_to_id[fencer_a],
                                "fencer_b_id": fencer_name_to_id[fencer_b],
                                "score_a": int(score_a),
                                "score_b": int(score_b),
                                "stage": stage,
                                "poule_number": (
                                    int(poule_number)
                                    if stage == "Poule"
                                    else None
                                ),
                                "round_name": (
                                    round_name.strip()
                                    if stage == "DE"
                                    else None
                                ),
                            }).execute()

                            st.success("Result saved.")
                            st.rerun()


# ============================================================
# STRENGTH RANKINGS
# ============================================================

elif page == "📈 Strength Rankings":
    st.header("📈 Strength Rankings")

    st.caption(
        "Current competitive strength: exact opponents, results and touches, emphasising recent bouts. "
        "No points for event prestige, DE round, seeding or final placing."
    )

    weapon = st.selectbox(
        "Weapon",
        [
            "Épée",
            "Foil",
            "Sabre",
        ],
        key="strength_weapon",
    )

    strength_data = (
        calculate_strength_rankings()
    )

    weapon_data = (
        strength_data[weapon]
    )

    leaderboard = (
        weapon_data["leaderboard"]
    )

    ranking_scope = st.radio(
        "Ranking region", ["All regions", "ACT only"],
        horizontal=True, key="strength_region_scope",
    )
    act_only = ranking_scope == "ACT only"
    regional_board = regional_strength_view(leaderboard, act_only)
    career_board = sorted(regional_board, key=lambda r: (r["career_rank"], r["fencer_id"]))
    career_scope_ranks = {r["fencer_id"]: i + 1 for i, r in enumerate(career_board)}
    ranking_period = st.radio("Ranking basis", ["Current strength", "Career strength"],
                              horizontal=True, key="strength_period_v071")
    career_view = ranking_period == "Career strength"
    display_board = career_board if career_view else regional_board
    st.caption("Current strength prioritises recent bouts; career strength weights all recorded bouts equally. "
               "Neither uses final placing or competition category. Old-only ratings drift toward 1500; "
               "low-coverage and stale estimates should not be treated as precise ranks.")
    if act_only:
        st.caption(
            "ACT fencers ranked using all their competition results, including national events. "
            "Profiles with an ACT region or a recognised ACT club and no recorded region are included. "
            "Missing regions can be corrected in Opponents."
        )

    col1, col2, col3 = st.columns(3)

    with col1:
        st.metric(
            "ACT rated fencers" if act_only else "Rated fencers",
            len(regional_board),
        )

    with col2:
        st.metric(
            "All-region bouts",
            weapon_data["bout_count"],
        )

    with col3:
        established_count = sum(
            1
            for row in regional_board
            if row["status"] == "Established"
        )

        st.metric(
            "Established",
            established_count,
        )

    if weapon_data["component_count"] > 1:
        st.warning(f"There are {weapon_data['component_count']} disconnected opponent networks for this weapon. "
                   "Ranks across these groups are provisional comparisons on a shared 1500 prior, not demonstrated relative strength.")
    if weapon_data["undated_bouts"]:
        st.caption(f"{weapon_data['undated_bouts']} undated bouts use minimal current weight, full career weight, and are excluded from rating history.")

    with st.expander("How the strength rating works"):
        st.write("Every scored competition bout links two exact fencer profiles. "
                 "A regularised Bradley–Terry-style model fits the whole network simultaneously. "
                 "New evidence about an opponent can change the interpretation of an older result.")
        st.write("Performance is 50% official win/loss and 50% touch share. "
                 "A 4–5 loss is stronger evidence than a 0–5 loss against the same person. "
                 "The model compares this blended score with the expected performance for the two fitted abilities.")
        st.write("Poules and DEs have equal base weight, regardless of format or event category. "
                 "Final placing, seeding, competition prestige, and bracket progression never enter the fit.")
        st.write(f"Recency is weighted with a {STRENGTH_RECENCY_HALF_LIFE_DAYS}-day half-life "
                 f"and a {STRENGTH_RECENCY_FLOOR:.0%} floor for current strength. Career strength uses equal weights. "
                 "A symmetric prior gently shrinks sparse "
                 "ratings toward 1500 so one result cannot produce an extreme estimate. "
                 "The ACT filter changes the displayed fencers, not their evidence.")
        st.write("Evidence coverage is a heuristic using weighted bout volume and unique opponents, "
                 "not a statistical confidence probability. Current ratings are provisional below 10 effective bouts or 5 unique opponents; no bouts within 90 days is marked stale. "
                 "Matchup estimates are approximate, not calibrated win probabilities.")
        st.write("Historical ratings are refitted using only results available on each date. "
                 "Last rated day change is the difference from the preceding dated network fit, "
                 "not an additive change from individual bouts. Current ratings can move when other people compete.")
        st.write("Training remains separate and can only change your private current-form estimate.")

    st.divider()

    me = get_me()

    if me:
        form_data = (
            calculate_my_current_form(
                strength_data
            )
        )

        my_form_row = (
            form_data[
                "weapons"
            ][weapon]
            if form_data
            else None
        )

        if (
            my_form_row
            and my_form_row[
                "has_evidence"
            ]
        ):
            st.subheader(
                "Your current form"
            )

            col_a, col_b, col_c = (
                st.columns(3)
            )

            with col_a:
                st.metric(
                    "Competition strength",
                    f"{my_form_row['competition_rating']:.0f}",
                )

            with col_b:
                st.metric(
                    "Current form",
                    f"{my_form_row['current_form_rating']:.0f}",
                    delta=(
                        f"{my_form_row['form_delta']:+.0f}"
                    ),
                )

            with col_c:
                if act_only:
                    if is_act_fencer(me):
                        act_others = [row for row in regional_board if row["fencer_id"] != me["id"]]
                        act_form_rank = 1 + sum(
                            row["rating"] > my_form_row["current_form_rating"] for row in act_others
                        )
                        st.metric("ACT form-equivalent rank", f"#{act_form_rank}/{len(act_others) + 1}")
                    else:
                        st.metric("ACT form-equivalent rank", "—")
                        st.caption("Set your profile region to ACT if applicable.")
                elif my_form_row["estimated_rank"]:
                    st.metric(
                        "Form-equivalent rank",
                        f"#{my_form_row['estimated_rank']}/{my_form_row['ranking_pool_size']}",
                    )
                else:
                    st.metric("Form-equivalent rank", "—")

            st.caption(
                "This overlay uses your recent training results against "
                "competition-rated opponents. It does not move anybody's "
                "competition leaderboard rating."
            )

    if not leaderboard:
        st.info(
            f"No imported {weapon} competition bouts yet."
        )

    elif not regional_board:
        st.info("No rated ACT fencers found. Check the region fields in Opponents.")
    else:
        minimum_bouts = st.selectbox(
            "Minimum competition bouts",
            [1, 3, 5, 10],
            index=0,
        )

        filtered = [
            row
            for row in display_board
            if row["bouts"] >= minimum_bouts
        ]

        if not filtered:
            st.info(
                "No fencers meet that minimum-bout filter."
            )

        else:
            if act_only:
                st.caption("ACT rank is within the complete ACT field; overall rank is across all regions. The minimum-bout filter hides rows without renumbering ranks.")
            display_rows = []

            for row in filtered:
                official_rank = (
                    row["official_rank"]
                    if row.get(
                        "official_rank"
                    )
                    is not None
                    else ""
                )

                display_rows.append({
                    **({"Current ACT rank": row["regional_rank"], "Current overall rank": row["rank"]}
                       if act_only else {"Current rank": row["rank"]}),
                    "Fencer": row["name"],
                    "Current rating": round(row["rating"]),
                    "Career rating": round(row["career_rating"]),
                    "Career ACT rank" if act_only else "Career rank": career_scope_ranks[row["fencer_id"]],
                    "Current − career": round(row["current_vs_career"]),
                    "Last rated day Δ": (
                        f"{row['last_comp_change']:+.0f}"
                    ),
                    "Evidence coverage": (
                        f"{row['confidence']:.0f}%"
                    ),
                    "Bouts": row["bouts"],
                    "Recent": (
                        f"{row['recent_wins']}W–"
                        f"{row['recent_losses']}L"
                    ),
                    "Record": (
                        f"{row['wins']}W–"
                        f"{row['losses']}L"
                    ),
                    "Win %": round(
                        row["win_rate"]
                    ),
                    "Status": row["status"],
                    "Club": row["club"],
                    "Region": row["region"],
                    "Official rank": official_rank,
                })

            ranking_df = pd.DataFrame(
                display_rows
            )

            st.dataframe(
                ranking_df,
                hide_index=True,
                use_container_width=True,
            )

            st.divider()
            st.subheader("Fencer rating detail")

            fencer_lookup = {row["fencer_id"]: row for row in filtered}
            selected_fencer_id = st.selectbox(
                "Fencer", list(fencer_lookup),
                format_func=lambda fid: f"{fencer_lookup[fid]['name']} · {fencer_lookup[fid]['club'] or 'Club unknown'} (#{fid})",
                key="strength_fencer_detail_v7",
            )
            selected_rating = fencer_lookup[selected_fencer_id]

            col_a, col_b = st.columns(2)

            with col_a:
                st.metric(
                    "Current ACT rank" if act_only else "Current app rank",
                    f"#{selected_rating['regional_rank'] if act_only else selected_rating['rank']}",
                )
                if act_only:
                    st.caption(f"Overall rank: #{selected_rating['rank']}")

            with col_b:
                st.metric(
                    "Current strength",
                    f"{selected_rating['rating']:.0f}",
                    delta=(
                        f"{selected_rating['last_comp_change']:+.0f} "
                        "last rated day"
                    ),
                )

            st.caption(f"Career strength: {selected_rating['career_rating']:.0f} • "
                       f"Career {'ACT ' if act_only else ''}rank #{career_scope_ranks[selected_fencer_id]} • "
                       f"Current minus career: {selected_rating['current_vs_career']:+.0f} points. "
                       "This gap is not a measured change in ability.")

            col_c, col_d = st.columns(2)

            with col_c:
                st.metric(
                    "Competition bouts",
                    selected_rating["bouts"],
                )

            with col_d:
                st.metric(
                    "Evidence coverage",
                    f"{selected_rating['confidence']:.0f}%",
                )

            st.write(
                f"**Competition record:** "
                f"{selected_rating['wins']}W–"
                f"{selected_rating['losses']}L"
                + (
                    f"–{selected_rating['draws']}D"
                    if selected_rating[
                        "draws"
                    ]
                    else ""
                )
            )

            st.write(
                f"**Recent {STRENGTH_RECENT_FORM_DAYS}-day form:** "
                f"{selected_rating['recent_wins']}W–"
                f"{selected_rating['recent_losses']}L"
                + (
                    f"–{selected_rating['recent_draws']}D"
                    if selected_rating["recent_draws"]
                    else ""
                )
            )

            st.write(
                f"**Status:** "
                f"{selected_rating['status']} • "
                f"effective bouts "
                f"{selected_rating['effective_bouts']:.1f}"
            )

            if selected_rating.get(
                "last_competition_name"
            ):
                st.caption(
                    "Latest rated competition: "
                    f"{selected_rating['last_competition_name']} "
                    f"({selected_rating['last_competition_date']})"
                )

            fencer_id = (
                selected_rating[
                    "fencer_id"
                ]
            )

            rating_history = (
                weapon_data[
                    "history"
                ].get(
                    fencer_id,
                    [],
                )
            )

            st.caption(f"{selected_rating['unique_opponents']} distinct opponents • "
                       f"connected network: {selected_rating['component_size']} fencers")
            st.subheader("Who this fencer has fenced")
            st.caption("The expected performance uses both fencers' current fitted ratings. "
                       "Above/below expectation is a retrospective diagnostic, not an independent prediction or additive rating change.")
            evidence_rows = []
            for e in reversed(selected_rating["opponent_evidence"]):
                evidence_rows.append({"Date": e["date"], "Opponent": e["opponent"],
                    "Opponent ID": e["opponent_id"], "Opponent rating": round(e["opponent_rating"]),
                    "Score": e["score"], "Result": e["result"],
                    "Performance": f"{e['actual']:.0%}", "Expected": f"{e['expected']:.0%}",
                    "Vs expected": f"{100*e['residual']:+.1f} pp", "Recency": f"{e['weight']:.0%}",
                    "Competition": e["competition"], "Stage": e["stage"]})
            st.dataframe(pd.DataFrame(evidence_rows), hide_index=True, use_container_width=True)

            if rating_history:
                st.subheader(
                    "Current-strength estimates over time"
                )

                chart_rows = []

                for step, point in enumerate(
                    rating_history,
                    start=1,
                ):
                    chart_rows.append({
                        "Date": point["date"],
                        "Rating": point[
                            "rating"
                        ],
                    })

                chart_df = pd.DataFrame(
                    chart_rows
                ).set_index("Date")

                st.line_chart(
                    chart_df["Rating"]
                )

                history_rows = []

                for point in reversed(
                    rating_history
                ):
                    history_rows.append({
                        "Date": point[
                            "date"
                        ],
                        "Competition": point[
                            "competition"
                        ],
                        "Stage": point[
                            "stage"
                        ],
                        "Rating": round(
                            point["rating"]
                        ),
                        "Change": (
                            f"{point['change']:+.1f}"
                        ),
                    })

                st.dataframe(
                    pd.DataFrame(
                        history_rows
                    ),
                    hide_index=True,
                    use_container_width=True,
                )


# ============================================================
# MY FORM
# ============================================================

elif page == "📊 My Form":
    st.header("📊 My Current Form")

    me = get_me()

    if not me:
        st.info(
            "Set your own profile using ⭐ Set as me in Opponents first."
        )

    else:
        strength_data = (
            calculate_strength_rankings()
        )

        form_data = (
            calculate_my_current_form(
                strength_data
            )
        )

        weapon = st.selectbox(
            "Weapon",
            [
                "Épée",
                "Foil",
                "Sabre",
            ],
            key="my_form_weapon",
        )

        row = (
            form_data[
                "weapons"
            ][weapon]
        )

        if not row[
            "has_evidence"
        ]:
            st.info(
                f"No {weapon} evidence yet. Import competition results "
                "or log training bouts against competition-rated opponents."
            )

        else:
            col1, col2, col3 = (
                st.columns(3)
            )

            with col1:
                st.metric(
                    "Competition strength",
                    f"{row['competition_rating']:.0f}",
                    delta=(
                        (
                            f"rank #{row['competition_rank']}"
                        )
                        if row[
                            "competition_rank"
                        ]
                        else "no comp rank"
                    ),
                )

            with col2:
                st.metric(
                    "Current form",
                    f"{row['current_form_rating']:.0f}",
                    delta=(
                        f"{row['form_delta']:+.0f} "
                        "vs competition"
                    ),
                )

            with col3:
                st.metric(
                    "Form-equivalent rank",
                    (
                        f"#{row['estimated_rank']}"
                        f"/{row['ranking_pool_size']}"
                        if row[
                            "estimated_rank"
                        ]
                        else "—"
                    ),
                )

            col4, col5, col6 = (
                st.columns(3)
            )

            with col4:
                st.metric(
                    "Evidence coverage",
                    f"{row['confidence']:.0f}%",
                )

            with col5:
                st.metric(
                    f"Rated training bouts",
                    row[
                        "rated_training_bouts"
                    ],
                )

            with col6:
                st.metric(
                    f"Recent {FORM_RECENT_DAYS}d",
                    (
                        f"{row['recent_wins']}W–"
                        f"{row['recent_losses']}L"
                    ),
                )

            st.subheader(
                "Recent opponent-adjusted performance"
            )

            if row[
                "recent_rated_bouts"
            ]:
                col7, col8, col9 = (
                    st.columns(3)
                )

                with col7:
                    st.metric(
                        "Expected wins",
                        f"{row['recent_expected_points']:.1f}",
                    )

                with col8:
                    st.metric(
                        "Actual wins",
                        f"{row['recent_actual_points']:.1f}",
                    )

                with col9:
                    st.metric(
                        "Vs expectation",
                        f"{row['recent_over_expected']:+.1f}",
                    )

            else:
                st.caption(
                    "No recent rated training bouts yet."
                )

            st.divider()
            st.subheader(
                "Session-by-session form"
            )

            if not row["history"]:
                st.caption(
                    "No training sessions against competition-rated "
                    "opponents yet."
                )

            else:
                display_rows = []

                for session in reversed(
                    row["history"]
                ):
                    display_rows.append({
                        "Date": session["date"],
                        "Type": session["session_type"],
                        "Location": session["location"],
                        "Rated bouts": session["rated_bouts"],
                        "Record": (
                            f"{session['wins']}W–"
                            f"{session['losses']}L"
                        ),
                        "Avg opponent": round(
                            session[
                                "average_opponent_rating"
                            ]
                        ),
                        "Expected wins": round(
                            session[
                                "expected_points"
                            ],
                            2,
                        ),
                        "Actual wins": round(
                            session[
                                "actual_points"
                            ],
                            2,
                        ),
                        "Vs expected": round(
                            session[
                                "over_expected"
                            ],
                            2,
                        ),
                        "Form change": round(
                            session[
                                "form_change"
                            ],
                            1,
                        ),
                        "Form after": round(
                            session[
                                "form_after"
                            ]
                        ),
                        "Assessment": (
                            session[
                                "label"
                            ]
                        ),
                        "Weight": (
                            f"{session['recency_weight']:.0%}"
                        ),
                    })

                st.dataframe(
                    pd.DataFrame(
                        display_rows
                    ),
                    use_container_width=True,
                    hide_index=True,
                )

            with st.expander(
                "How current form works"
            ):
                st.write(
                    "Your **current competitive strength** is the recent-weighted "
                    "competition-only rating used for current form. Career strength is a separate all-history comparison."
                )

                st.write(
                    "Your **current form** starts from the whole-network competition "
                    "rating; its existing win-based training calculation is unchanged. Its matchup and expected-win figures are rough estimates, not calibrated probabilities. It uses your training and lesson bouts "
                    "against opponents who already have competition ratings."
                )

                st.write(
                    "Only **your** current-form estimate moves. "
                    "A training loss or win never changes the opponent's "
                    "competition rating."
                )

                st.write(
                    f"Training uses **K = {FORM_TRAINING_K_FACTOR:.0f}** "
                    f"and a **{FORM_TRAINING_HALF_LIFE_DAYS}-day half-life**, "
                    f"with only a {FORM_TRAINING_FLOOR:.0%} long-term floor. "
                    "This is a separate training signal, not a second competition result."
                )

                st.write(
                    "A small score-margin modifier is included, capped at "
                    f"{FORM_MARGIN_BONUS_CAP:.0%}; win/loss remains by far "
                    "the main signal."
                )

                st.write(
                    "Your diary rating, feelings and written notes do **not** "
                    "directly alter the numerical form rating. They remain "
                    "separate evidence for tactical analysis."
                )


# ============================================================
# SESSION HISTORY
# ============================================================

elif page == "📚 Session History":
    st.header("Session History")

    sessions = (
        supabase
        .table("sessions")
        .select("*")
        .not_.is_("ended_at", "null")
        .order("session_date", desc=True)
        .execute()
        .data
    )

    if not sessions:
        st.info("No completed sessions yet.")
    else:
        session_lookup = {}

        for session in sessions:
            label = (
                f"{session['session_date']} • "
                f"{session['session_type']} • "
                f"{session['weapon']}"
            )

            if session.get("location"):
                label += f" • {session['location']}"

            session_lookup[label] = session

        selected_label = st.selectbox(
            "Select session",
            list(session_lookup.keys()),
        )

        selected_session = session_lookup[selected_label]

        st.divider()
        st.header(selected_label)

        session_bouts = (
            supabase
            .table("bouts")
            .select("*")
            .eq("session_id", selected_session["id"])
            .order("created_at")
            .execute()
            .data
        )

        people = opponent_map()

        wins = losses = 0
        touches_for = touches_against = 0

        for bout in session_bouts:
            touches_for += bout["my_score"]
            touches_against += bout["opponent_score"]

            if bout["my_score"] > bout["opponent_score"]:
                wins += 1
            elif bout["my_score"] < bout["opponent_score"]:
                losses += 1

        col1, col2, col3 = st.columns(3)
        col1.metric("Bouts", len(session_bouts))
        col2.metric("Record", f"{wins}–{losses}")
        col3.metric("Indicator", f"{touches_for - touches_against:+d}")

        # ----------------------------------------------------
        # OPPONENT-ADJUSTED SESSION PERFORMANCE
        # ----------------------------------------------------

        if normalize_name(
            selected_session.get(
                "session_type"
            )
        ) != "competition":
            history_strength_data = (
                calculate_strength_rankings()
            )

            history_form_data = (
                calculate_my_current_form(
                    history_strength_data
                )
            )

            history_weapon = (
                canonical_weapon(
                    selected_session.get(
                        "weapon"
                    )
                )
            )

            adjusted_summary = None

            if history_form_data:
                adjusted_summary = (
                    history_form_data[
                        "weapons"
                    ][history_weapon][
                        "by_session"
                    ].get(
                        selected_session[
                            "id"
                        ]
                    )
                )

            if adjusted_summary:
                st.subheader(
                    "Opponent-adjusted performance"
                )

                col_a, col_b, col_c = (
                    st.columns(3)
                )

                with col_a:
                    st.metric(
                        "Rated bouts",
                        adjusted_summary[
                            "rated_bouts"
                        ],
                    )

                with col_b:
                    st.metric(
                        "Actual / expected",
                        (
                            f"{adjusted_summary['actual_points']:.1f} / "
                            f"{adjusted_summary['expected_points']:.1f}"
                        ),
                        delta=(
                            f"{adjusted_summary['over_expected']:+.1f}"
                        ),
                    )

                with col_c:
                    st.metric(
                        "Form change",
                        f"{adjusted_summary['form_change']:+.0f}",
                    )

                st.caption(
                    f"**{adjusted_summary['label']}** • "
                    f"average rated opponent strength "
                    f"{adjusted_summary['average_opponent_rating']:.0f} • "
                    f"form {adjusted_summary['form_before']:.0f} → "
                    f"{adjusted_summary['form_after']:.0f}"
                )

        if selected_session.get("overall_rating"):
            st.write(
                f"**Overall rating:** "
                f"{selected_session['overall_rating']}/10"
            )

        if selected_session.get("what_i_learned"):
            st.subheader("What I learned")
            st.write(selected_session["what_i_learned"])

        if selected_session.get("what_to_work_on"):
            st.subheader("What to work on")
            st.write(selected_session["what_to_work_on"])

        if selected_session.get("session_notes"):
            st.subheader("Session diary")
            st.write(selected_session["session_notes"])

        st.divider()
        st.subheader("Bouts")

        for bout in session_bouts:
            person = people.get(bout["opponent_id"])
            opponent = person["name"] if person else "Unknown"

            result = get_result_icon(
                bout["my_score"],
                bout["opponent_score"],
            )

            st.write(
                f"**{result} {bout['my_score']}–{bout['opponent_score']}** "
                f"vs {opponent}"
            )

            if bout.get("notes"):
                st.caption(bout["notes"])


# ============================================================
# BOUT HISTORY
# ============================================================

elif page == "📖 Bout History":
    st.header("Bout History")

    bouts = get_bouts()

    if not bouts:
        st.info("No bouts recorded yet.")
    else:
        for bout in bouts:
            person = bout.get("opponent")
            opponent = person["name"] if person else "Unknown"

            result = get_result_icon(
                bout["my_score"],
                bout["opponent_score"],
            )

            st.subheader(
                f"{result} {bout['my_score']}–{bout['opponent_score']} "
                f"vs {opponent}"
            )

            if bout.get("created_at"):
                st.caption(bout["created_at"][:10])

            if bout.get("feeling") is not None:
                st.write(
                    f"**How well I fenced:** {bout['feeling']}/10"
                )

            if bout.get("notes"):
                st.write(bout["notes"])

            if bout.get("what_worked"):
                st.write(
                    "**Worked:** " + bout["what_worked"]
                )

            if bout.get("what_didnt"):
                st.write(
                    "**Didn't work:** " + bout["what_didnt"]
                )

            st.divider()
