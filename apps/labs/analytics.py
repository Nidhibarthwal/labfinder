from collections import Counter, defaultdict
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from django.db.models import Avg, Count, Q
from django.utils import timezone

from apps.enquiries.models import Enquiry, LabLead
from apps.labs.models import BranchItem, LabAnalyticsEvent


CHANNEL_LABELS = [
    ("ai_search", "AI Easy Search Match", "#033931"),
    ("category_city", "Category & City Rankings", "#059669"),
    ("direct_google", "Google / Direct Profile Link", "#f5b800"),
    ("multi_lab", "Multi-Lab Quote Comparison", "#94a3b8"),
]


def _ensure_session_key(request) -> str:
    try:
        if not request.session.session_key:
            request.session.save()
        return (request.session.session_key or "")[:64]
    except Exception:
        return ""


def _detect_channel_and_query(request):
    """
    Infers traffic channel and search query from request GET params or HTTP_REFERER.
    """
    src = (request.GET.get("src") or "").strip().lower()
    query = (request.GET.get("q") or "").strip()
    referer = request.META.get("HTTP_REFERER", "") or ""
    ref_path = ""
    ref_qs = {}
    if referer:
        try:
            parsed = urlparse(referer)
            ref_path = (parsed.path or "").lower()
            ref_qs = parse_qs(parsed.query)
        except Exception:
            pass

    if not query and ref_qs:
        for k in ("q", "query", "search", "keyword", "test"):
            vals = ref_qs.get(k)
            if vals and vals[0].strip():
                query = vals[0].strip()
                break

    if src in ("ai_search", "category_city", "direct_google", "multi_lab"):
        channel = src
    elif "/labs/" in ref_path:
        channel = "category_city"
    elif "search" in ref_path:
        channel = "ai_search"
    elif "enquiry" in ref_path or "compare" in ref_path:
        channel = "multi_lab"
    else:
        channel = "direct_google"

    return channel, query[:255]


def _detect_buyer_city(request, fallback_city: str = "") -> str:
    for candidate in (
        request.GET.get("city"),
        request.GET.get("location"),
        request.session.get("selected_city") if hasattr(request, "session") else None,
        request.session.get("user_city") if hasattr(request, "session") else None,
        fallback_city,
    ):
        val = (candidate or "").strip()
        if val:
            return val.split(",")[0].strip()[:120]
    return ""


def record_search_impressions(request, labs, query: str = "", channel: str = "ai_search", buyer_city: str = ""):
    """
    Bulk-records search_impression events for labs displayed in search or SEO listings.
    Silently no-ops on error so analytics never impacts user-facing pages.
    """
    try:
        lab_list = list(labs or [])[:50]
        if not lab_list:
            return
        session_key = _ensure_session_key(request)
        clean_query = (query or "").strip()[:255]
        clean_city = _detect_buyer_city(request, fallback_city=buyer_city)
        events = []
        for idx, lab in enumerate(lab_list):
            lab_id = lab.get("id") or lab.get("pk") if isinstance(lab, dict) else getattr(lab, "pk", None)
            if not lab_id:
                continue
            events.append(
                LabAnalyticsEvent(
                    lab_id=lab_id,
                    event_type="search_impression",
                    session_key=session_key,
                    search_query=clean_query,
                    rank_position=idx + 1,
                    channel=channel,
                    buyer_city=clean_city,
                )
            )
        if events:
            LabAnalyticsEvent.objects.bulk_create(events)
    except Exception:
        pass


def record_profile_view(request, lab):
    """
    Records a real profile_view event when a visitor opens a lab detail page.
    Skips recording when the logged-in lab owner views their own profile.
    """
    try:
        if not lab:
            return
        if request.user.is_authenticated and getattr(request.user, "lab_user", None) == lab:
            return
        session_key = _ensure_session_key(request)
        channel, query = _detect_channel_and_query(request)
        buyer_city = _detect_buyer_city(request, fallback_city=lab.lab_city or "")
        LabAnalyticsEvent.objects.create(
            lab=lab,
            event_type="profile_view",
            session_key=session_key,
            search_query=query,
            channel=channel,
            buyer_city=buyer_city,
        )
    except Exception:
        pass


def _format_duration(avg_seconds) -> tuple:
    if not avg_seconds or avg_seconds <= 0:
        return "0s", "New"
    secs = int(round(float(avg_seconds)))
    mins, rem = divmod(secs, 60)
    label = f"{mins}m {rem}s" if mins > 0 else f"{rem}s"
    if secs >= 120:
        tier = "High"
    elif secs >= 45:
        tier = "Medium"
    else:
        tier = "Low"
    return label, tier


def _pct_delta(current: int, previous: int):
    if previous <= 0:
        if current > 0:
            return {"text": f"↑ {current}", "positive": True}
        return {"text": "0%", "positive": True}
    diff = round(((current - previous) / previous) * 100)
    if diff >= 0:
        return {"text": f"↑ {diff}%", "positive": True}
    return {"text": f"↓ {abs(diff)}%", "positive": False}


def _enquiries_for_lab_in_range(branch, start_dt, end_dt):
    """
    Counts real enquiries reaching this lab (either direct `Enquiry.lab=branch`
    or matched `LabLead.lab=branch`) in [start_dt, end_dt).
    """
    lead_enq_ids = set(
        LabLead.objects.filter(
            lab=branch, created_at__gte=start_dt, created_at__lt=end_dt
        ).values_list("enquiry_id", flat=True)
    )
    direct_enq_ids = set(
        Enquiry.objects.filter(
            lab=branch, created_at__gte=start_dt, created_at__lt=end_dt
        ).values_list("id", flat=True)
    )
    return lead_enq_ids | direct_enq_ids


def get_lab_analytics_context(branch, days: int = 30) -> dict:
    """
    Builds 100% dynamic analytics context for `/dashboard/?tab=analytics`.
    Paid Analytics is unlocked strictly for Growth or Pro promotional plans
    (`branch.promotional_tier in ('growth', 'pro')`).
    """
    if days not in (7, 30, 90):
        days = 30

    is_paid_analytics = bool(branch and branch.promotional_tier in ("growth", "pro"))
    plan_tier = branch.promotional_tier if branch else "basic"

    now = timezone.now()
    start_dt = now - timedelta(days=days)
    prev_start_dt = start_dt - timedelta(days=days)

    if not branch:
        return {
            "is_paid_analytics": False,
            "analytics_plan_tier": "basic",
            "analytics_days": days,
            "analytics": {},
        }

    # Current & previous period events
    curr_qs = LabAnalyticsEvent.objects.filter(lab=branch, created_at__gte=start_dt)
    prev_qs = LabAnalyticsEvent.objects.filter(
        lab=branch, created_at__gte=prev_start_dt, created_at__lt=start_dt
    )

    search_impressions = curr_qs.filter(event_type="search_impression").count()
    prev_impressions = prev_qs.filter(event_type="search_impression").count()

    profile_views_qs = curr_qs.filter(event_type="profile_view")
    profile_views = profile_views_qs.count()
    prev_views = prev_qs.filter(event_type="profile_view").count()

    scope_clicks = curr_qs.filter(event_type="scope_click").count()
    quote_opens = curr_qs.filter(event_type="quote_open").count()

    curr_enq_ids = _enquiries_for_lab_in_range(branch, start_dt, now)
    prev_enq_ids = _enquiries_for_lab_in_range(branch, prev_start_dt, start_dt)
    enquiries_sent = len(curr_enq_ids)
    prev_enquiries = len(prev_enq_ids)
    enq_diff = enquiries_sent - prev_enquiries
    enquiries_delta = {
        "text": f"↑ {enq_diff}" if enq_diff >= 0 else f"↓ {abs(enq_diff)}",
        "positive": enq_diff >= 0,
    }

    avg_eng_sec = curr_qs.filter(
        event_type="engagement", duration_seconds__gt=0
    ).aggregate(avg=Avg("duration_seconds"))["avg"]
    avg_engagement_label, engagement_tier = _format_duration(avg_eng_sec)

    scope_ctr_pct = round((scope_clicks / profile_views) * 100, 1) if profile_views > 0 else 0.0

    # Dynamic missed quote clicks % for Free banner
    if quote_opens > 0:
        missed_quote_pct = max(0, min(100, round((1 - (enquiries_sent / quote_opens)) * 100)))
    elif profile_views > 0:
        missed_quote_pct = max(0, min(100, round((1 - (enquiries_sent / profile_views)) * 100)))
    else:
        missed_quote_pct = 0

    # ── Profile Engagement Over Time (bucketed into clean bars) ──
    num_buckets = 7 if days == 7 else 12
    bucket_span = timedelta(days=days) / num_buckets
    bucket_edges = [start_dt + bucket_span * i for i in range(num_buckets + 1)]
    bucket_labels = [edge.strftime("%b %-d") for edge in bucket_edges[:-1]]

    views_buckets = [0] * num_buckets
    scope_buckets = [0] * num_buckets
    quotes_buckets = [0] * num_buckets

    def _bucket_index(dt):
        if dt < start_dt:
            return -1
        idx = int((dt - start_dt).total_seconds() // bucket_span.total_seconds())
        return min(num_buckets - 1, max(0, idx))

    for ev_type, ev_dt in curr_qs.filter(
        event_type__in=("profile_view", "scope_click")
    ).values_list("event_type", "created_at"):
        b = _bucket_index(ev_dt)
        if b >= 0:
            if ev_type == "profile_view":
                views_buckets[b] += 1
            elif ev_type == "scope_click":
                scope_buckets[b] += 1

    for enq_dt in Enquiry.objects.filter(id__in=curr_enq_ids).values_list("created_at", flat=True):
        b = _bucket_index(enq_dt)
        if b >= 0:
            quotes_buckets[b] += 1

    # ── 5-Stage Buyer Conversion Funnel ──
    funnel_base = max(search_impressions, profile_views, enquiries_sent, 1)

    def _safe_pct(numerator: int, denominator: int, fallback_if_positive: float = 0.0) -> float:
        if numerator <= 0:
            return 0.0
        if denominator <= 0:
            return fallback_if_positive
        return min(100.0, round((numerator / denominator) * 100, 1))

    visit_rate = _safe_pct(profile_views, search_impressions, fallback_if_positive=100.0)
    scope_rate = _safe_pct(scope_clicks, profile_views, fallback_if_positive=100.0)
    quote_open_denom = scope_clicks if scope_clicks > 0 else profile_views
    quote_open_rate = _safe_pct(quote_opens, quote_open_denom, fallback_if_positive=100.0)
    submit_denom = quote_opens if quote_opens > 0 else profile_views
    submit_rate = _safe_pct(enquiries_sent, submit_denom, fallback_if_positive=100.0)

    funnel_steps = [
        {
            "label": "1. Search Impressions",
            "count": search_impressions,
            "rate_text": "100%" if search_impressions > 0 else "0%",
            "bar_pct": min(100, round((search_impressions / funnel_base) * 100)) if search_impressions > 0 else 0,
            "color": "#033931",
            "rate_color": "#64748b",
        },
        {
            "label": "2. Profile Visits",
            "count": profile_views,
            "rate_text": f"{visit_rate}%" if search_impressions > 0 else ("100% Direct" if profile_views > 0 else "0.0%"),
            "bar_pct": min(100, round((profile_views / funnel_base) * 100)) if profile_views > 0 else 0,
            "color": "#0c6b58",
            "rate_color": "#059669",
        },
        {
            "label": "3. Viewed Tests & Certificates",
            "count": scope_clicks,
            "rate_text": f"{scope_rate}%",
            "bar_pct": min(100, round((scope_clicks / funnel_base) * 100)),
            "color": "#10b981",
            "rate_color": "#059669",
        },
        {
            "label": "4. Opened Quote / Contact",
            "count": quote_opens,
            "rate_text": f"{quote_open_rate}%",
            "bar_pct": min(100, round((quote_opens / funnel_base) * 100)),
            "color": "#f5b800",
            "rate_color": "#d97706",
        },
        {
            "label": "5. Submitted Enquiry",
            "count": enquiries_sent,
            "rate_text": f"{submit_rate}%",
            "bar_pct": min(100, round((enquiries_sent / funnel_base) * 100)),
            "color": "#0f172a",
            "rate_color": "#059669",
        },
    ]

    # Dynamic Funnel Insight based on actual unpriced tests in BranchItem
    unpriced_tests = BranchItem.objects.filter(
        lab=branch, is_public=True
    ).filter(Q(complete_test_charges__isnull=True) | Q(complete_test_charges__lte=0)).count()
    total_tests = BranchItem.objects.filter(lab=branch, is_public=True).count()
    if unpriced_tests > 0:
        funnel_insight = (
            f"Adding pricing to {unpriced_tests} unpriced test{'s' if unpriced_tests != 1 else ''} "
            f"in your scope can help lift Step 3 → 4 quote conversion."
        )
    elif total_tests == 0:
        funnel_insight = "Publish your accredited test scope & pricing in Test & Scope to capture buyer searches."
    else:
        funnel_insight = f"All {total_tests} published tests include transparent pricing — optimized for Step 3 → 4 conversion."

    # ── Top Buyer Search Queries ──
    query_impr = defaultdict(lambda: {"impressions": 0, "ranks": [], "clicks": 0})
    for q_str, rank in curr_qs.filter(event_type="search_impression").exclude(search_query="").values_list("search_query", "rank_position"):
        key = q_str.strip()
        if not key:
            continue
        query_impr[key]["impressions"] += 1
        if rank:
            query_impr[key]["ranks"].append(rank)

    for q_str in curr_qs.filter(event_type="profile_view").exclude(search_query="").values_list("search_query", flat=True):
        key = q_str.strip()
        if not key:
            continue
        query_impr[key]["clicks"] += 1

    top_queries = []
    for q_text, stats in sorted(
        query_impr.items(),
        key=lambda kv: (kv[1]["impressions"], kv[1]["clicks"]),
        reverse=True,
    )[:6]:
        impr = stats["impressions"]
        clicks = stats["clicks"]
        ctr = round((clicks / impr) * 100, 1) if impr > 0 else 0.0
        avg_rank = round(sum(stats["ranks"]) / len(stats["ranks"]), 1) if stats["ranks"] else None
        top_queries.append({
            "query": q_text,
            "impressions": impr,
            "clicks": clicks,
            "ctr": f"{ctr:.1f}%",
            "avg_rank": f"#{avg_rank:.1f}" if avg_rank is not None else "—",
            "rank_good": avg_rank is not None and avg_rank <= 2.5,
        })

    # ── Traffic Acquisition Channels ──
    channel_counts = Counter(
        curr_qs.filter(event_type__in=("profile_view", "search_impression")).values_list("channel", flat=True)
    )
    total_ch = sum(channel_counts.values())
    traffic_channels = []
    for ch_key, ch_label, ch_color in CHANNEL_LABELS:
        cnt = channel_counts.get(ch_key, 0)
        pct = round((cnt / total_ch) * 100) if total_ch > 0 else 0
        traffic_channels.append({
            "key": ch_key,
            "label": ch_label,
            "count": cnt,
            "pct": pct,
            "color": ch_color,
        })

    # ── Top Buyer Cities ──
    city_counts = Counter(
        c.strip()
        for c in curr_qs.filter(event_type__in=("profile_view", "search_impression"))
        .exclude(buyer_city="")
        .values_list("buyer_city", flat=True)
        if c and c.strip()
    )
    total_cities = sum(city_counts.values())
    top_buyer_cities = [
        {"city": city_name, "count": cnt, "pct": round((cnt / total_cities) * 100)}
        for city_name, cnt in city_counts.most_common(6)
    ] if total_cities > 0 else []

    analytics_data = {
        "search_impressions": search_impressions,
        "impressions_delta": _pct_delta(search_impressions, prev_impressions),
        "profile_views": profile_views,
        "views_delta": _pct_delta(profile_views, prev_views),
        "enquiries_sent": enquiries_sent,
        "enquiries_delta": enquiries_delta,
        "scope_clicks": scope_clicks,
        "scope_ctr_pct": f"{scope_ctr_pct:.1f}%",
        "avg_engagement_label": avg_engagement_label,
        "engagement_tier": engagement_tier,
        "missed_quote_pct": missed_quote_pct,
        "funnel_steps": funnel_steps,
        "funnel_insight": funnel_insight,
        "top_queries": top_queries,
        "traffic_channels": traffic_channels,
        "top_buyer_cities": top_buyer_cities,
        "chart_payload": {
            "labels": bucket_labels,
            "views": views_buckets,
            "scope": scope_buckets,
            "quotes": quotes_buckets,
        },
    }

    return {
        "is_paid_analytics": is_paid_analytics,
        "analytics_plan_tier": plan_tier,
        "analytics_days": days,
        "analytics": analytics_data,
    }
