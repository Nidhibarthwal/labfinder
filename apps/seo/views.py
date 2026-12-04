import json
import re
from collections import Counter, defaultdict
from datetime import date

from django.db.models import Avg, Count, F, Min, Q
from django.shortcuts import get_object_or_404, render
from django.urls import reverse

from apps.enquiries.models import LabReview
from apps.labs.models import Accreditation, Branch, BranchItem, TestingPackage
from apps.seo.models import SEOLandingPage
from apps.seo.services import get_top_count_tier


def _lab_initials(name: str) -> str:
    words = [w for w in re.split(r"[\s\-&/.,()]+", (name or "").strip()) if w]
    if not words:
        return "LF"
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[1][0]).upper()


def _split_tokens(raw_value: str) -> list:
    if not raw_value:
        return []
    parts = [p.strip() for p in re.split(r"[,;|/\n]+", str(raw_value)) if p.strip()]
    seen = set()
    out = []
    for p in parts:
        key = p.lower()
        if key not in seen and len(p) <= 60:
            seen.add(key)
            out.append(p)
    return out


def _build_explorer_data(top_labs, city: str, display_category: str, location_top_labs=None):
    """
    Batch-fetches accreditations, standards, pricing, and verified reviews for
    `top_labs` and `location_top_labs` (zero N+1 queries) and returns structured
    dicts for the Interactive Lab Explorer, Editor's Top 3 Picks (same location),
    and Filter Pills.
    """
    location_top_labs = list(location_top_labs or [])
    if not top_labs and not location_top_labs:
        return [], [], []

    all_unique_labs = []
    seen_ids = set()
    for lab in list(top_labs) + location_top_labs:
        if lab.pk not in seen_ids:
            seen_ids.add(lab.pk)
            all_unique_labs.append(lab)

    lab_ids = [lab.pk for lab in all_unique_labs]

    # 1. Active Accreditations
    accred_map = defaultdict(list)
    for acc in (
        Accreditation.objects.filter(lab_id__in=lab_ids, active=True)
        .select_related("accred")
        .only("lab_id", "name", "accred__name")
    ):
        label = (acc.name or (acc.accred.name if acc.accred else "") or "").strip()
        if label and label not in accred_map[acc.lab_id]:
            accred_map[acc.lab_id].append(label)

    # 2. Standards & Item Pricing
    standards_map = defaultdict(list)
    min_price_map = {}
    for item in BranchItem.objects.filter(lab_id__in=lab_ids, is_public=True).values(
        "lab_id", "is_number", "complete_test_charges"
    ):
        lid = item["lab_id"]
        std = (item.get("is_number") or "").strip()
        if std and std not in standards_map[lid] and len(standards_map[lid]) < 6:
            standards_map[lid].append(std)
        charge = item.get("complete_test_charges")
        if charge and charge > 0:
            if lid not in min_price_map or charge < min_price_map[lid]:
                min_price_map[lid] = charge

    # 3. Package Pricing fallback
    for row in (
        TestingPackage.objects.filter(lab_id__in=lab_ids, is_active=True, price__gt=0)
        .values("lab_id")
        .annotate(min_p=Min("price"))
    ):
        lid = row["lab_id"]
        p = row["min_p"]
        if p and (lid not in min_price_map or p < min_price_map[lid]):
            min_price_map[lid] = p

    # 4. Verified Reviews
    reviews_by_lab = defaultdict(list)
    for rev in (
        LabReview.objects.filter(
            lab_id__in=lab_ids, is_approved=True, is_hidden_by_lab=False
        )
        .select_related("user")
        .order_by("-overall_rating", "-created_at")
    ):
        reviews_by_lab[rev.lab_id].append(rev)

    enquiry_base_url = reverse("enquiry_now")
    current_year = date.today().year
    discipline_counter = Counter()

    def _serialize_lab(lab, rank: int, track_disciplines: bool = True) -> dict:
        lid = lab.pk
        lab_name = (lab.lab_name or "Accredited Testing Laboratory").strip()

        # Accreditations strictly from Accreditation table (active=True)
        accreds = []
        seen_accred_keys = set()
        for acc_name in accred_map.get(lid, []):
            clean = (acc_name or "").strip()
            if clean and clean.lower() not in seen_accred_keys:
                seen_accred_keys.add(clean.lower())
                accreds.append(clean)
        accreds = accreds[:5]

        # Standards / Disciplines
        standards = list(standards_map.get(lid, []))
        disciplines = _split_tokens(lab.discipline_name)
        groups = _split_tokens(lab.group_name)
        if not standards:
            standards = (disciplines + groups)[:6]
        if not standards and display_category:
            standards = [display_category]

        if track_disciplines:
            for d in disciplines:
                discipline_counter[d] += 1

        # Reviews & Rating
        lab_revs = reviews_by_lab.get(lid, [])
        review_count = len(lab_revs)
        if review_count > 0:
            avg_rating = round(
                sum(float(r.overall_rating or 5.0) for r in lab_revs) / review_count, 1
            )
            top_rev = next(
                (r for r in lab_revs if r.summary and r.summary.strip()), None
            )
        else:
            avg_rating = None
            top_rev = None

        # Price
        min_price = min_price_map.get(lid)
        starting_cost = f"₹{int(min_price):,}+" if min_price else "On Quote"

        # Facility / Sample pickup
        if lab.mobile_facility:
            sample_pickup = "Mobile & Lab"
        elif lab.site_facility and lab.permanent_facility:
            sample_pickup = "Lab & On-Site"
        elif lab.site_facility:
            sample_pickup = "On-Site Testing"
        else:
            sample_pickup = "Drop / Courier"

        # Experience
        est_year = lab.establishment_year or (
            lab.establishment_date.year if lab.establishment_date else None
        )
        if est_year and 1900 <= est_year <= current_year:
            yrs = max(1, current_year - est_year)
            experience = f"{yrs}+ yrs"
        else:
            experience = "Verified"

        # Turnaround
        turnaround = "Standard TAT"
        if isinstance(lab.category_data, dict):
            tat_val = (
                lab.category_data.get("turnaround_time")
                or lab.category_data.get("tat")
                or ""
            )
            if tat_val:
                turnaround = str(tat_val).strip()[:28]

        # Location
        lab_city = (lab.lab_city or city or "").strip()
        state_name = lab.lab_state.name if lab.lab_state else ""
        short_location = f"{lab_city}, {state_name}" if state_name and state_name.lower() != lab_city.lower() else lab_city
        full_address = (lab.lab_address or "").strip()
        location_line = full_address if full_address and len(full_address) <= 90 else (short_location or city)

        # Description
        desc = (lab.description or "").strip()
        if not desc:
            scope_str = ", ".join(disciplines[:3] or groups[:2] or [display_category])
            desc = f"Accredited {scope_str} laboratory in {lab_city or city} offering verified testing, calibration, and certified compliance reports."

        # Highlights (3 check-pills inside warm card)
        highlights = []
        if lab.NABL_code:
            highlights.append("NABL Accredited")
        if lab.BIS_code:
            highlights.append("BIS Approved")
        if lab.site_facility or lab.mobile_facility:
            highlights.append("On-Site Capability")
        for d in disciplines:
            if len(highlights) < 3 and d not in highlights:
                highlights.append(d)
        for fallback_hl in ("ISO/IEC 17025 Scope", "Verified Certificates", "Direct Quotation"):
            if len(highlights) < 3 and fallback_hl not in highlights:
                highlights.append(fallback_hl)
        highlights = highlights[:3]

        # Quote / Feedback
        if top_rev:
            quote = top_rev.summary.strip()
            quote_author = f"{top_rev.display_name} · Verified Client"
        else:
            accred_summary = ", ".join(accreds[:2]) if accreds else "testing"
            quote = (
                f"Verified {accred_summary} facility in {lab_city or city} "
                f"specializing in {', '.join(standards[:3])}. Request a direct quote for test methods, pricing, and turnaround."
            )
            quote_author = "LabFinder360 Verified Directory"

        # Filter tags
        filter_tags = ["all"]
        if any("nabl" in a.lower() for a in accreds):
            filter_tags.append("nabl")
        if any("bis" in a.lower() for a in accreds):
            filter_tags.append("bis")
        if lab.site_facility or lab.mobile_facility:
            filter_tags.append("onsite")
        if review_count > 0:
            filter_tags.append("reviewed")
        for d in disciplines:
            slug_d = re.sub(r"[^a-z0-9]+", "-", d.lower()).strip("-")
            if slug_d:
                filter_tags.append(f"disc-{slug_d}")

        # Logo URL
        logo_url = ""
        if lab.lab_logo:
            try:
                logo_url = lab.lab_logo.url
            except Exception:
                logo_url = ""

        # Editor pick footnote
        pick_highlight = (
            ", ".join(disciplines[:2])
            if disciplines
            else (
                f"{len(standards)} verified standards"
                if standards_map.get(lid)
                else (f"{', '.join(accreds[:2])}" if accreds else display_category)
            )
        )

        return {
            "id": str(lid),
            "rank": rank,
            "name": lab_name,
            "initials": _lab_initials(lab_name),
            "logo_url": logo_url,
            "city": lab_city or city,
            "short_location": short_location or city,
            "location_line": location_line,
            "description": desc,
            "rating": avg_rating,
            "rating_display": f"{avg_rating:.1f}" if avg_rating is not None else "Verified",
            "review_count": review_count,
            "review_label": f"{review_count} verified review{'s' if review_count != 1 else ''}" if review_count > 0 else "Verified Laboratory",
            "is_verified": bool(lab.NABL_code or lab.BIS_code or lab.is_active),
            "accreditations": accreds,
            "accred_inline": ", ".join(accreds[:3]),
            "standards": standards,
            "turnaround": turnaround,
            "starting_cost": starting_cost,
            "sample_pickup": sample_pickup,
            "experience": experience,
            "highlights": highlights,
            "quote": quote,
            "quote_author": quote_author,
            "pick_highlight": pick_highlight,
            "profile_url": lab.get_absolute_url(),
            "enquiry_url": f"{enquiry_base_url}?lab_id={lid}",
            "filter_tags": filter_tags,
        }

    labs_data = [
        _serialize_lab(lab, rank=idx + 1, track_disciplines=True)
        for idx, lab in enumerate(top_labs)
    ]

    # Build dynamic filter pills
    filter_pills = [{"key": "all", "label": f"All Top {len(labs_data)}"}]
    if any("nabl" in l["filter_tags"] for l in labs_data):
        filter_pills.append({"key": "nabl", "label": "NABL Accredited"})
    if any("bis" in l["filter_tags"] for l in labs_data):
        filter_pills.append({"key": "bis", "label": "BIS Approved"})
    if any("onsite" in l["filter_tags"] for l in labs_data):
        filter_pills.append({"key": "onsite", "label": "On-Site / Mobile Testing"})
    if any("reviewed" in l["filter_tags"] for l in labs_data):
        filter_pills.append({"key": "reviewed", "label": "Client Reviewed"})
    for disc_name, _cnt in discipline_counter.most_common(3):
        if len(filter_pills) >= 6:
            break
        slug_d = re.sub(r"[^a-z0-9]+", "-", disc_name.lower()).strip("-")
        if slug_d:
            filter_pills.append({"key": f"disc-{slug_d}", "label": disc_name})

    # Build Editor's Top 3 Picks from the top 3 labs of the same location (city)
    city_upper = (city or "").strip().upper()[:22]
    pick_badges = [
        {"badge": "#1 OVERALL LEADER", "theme": "dark"},
        {"badge": f"#2 TOP RATED IN {city_upper}" if city_upper else "#2 TOP RATED", "theme": "mint"},
        {"badge": "#3 VERIFIED SPECIALIST", "theme": "amber"},
    ]
    pick_source = location_top_labs[:3] if location_top_labs else top_labs[:3]
    editor_picks = []
    for i, lab in enumerate(pick_source):
        lab_item = _serialize_lab(lab, rank=i + 1, track_disciplines=False)
        editor_picks.append({
            **lab_item,
            "pick_badge": pick_badges[i]["badge"],
            "pick_theme": pick_badges[i]["theme"],
        })

    return labs_data, editor_picks, filter_pills


def seo_landing_page_view(request, slug):
    """
    Renders the programmatic SEO landing page for top laboratories in a category and city.
    Features:
      - Hero + dynamic filter pills
      - Editor's Top 3 Picks
      - Interactive Lab Explorer (ranked list + sticky dossier inspector + side-by-side compare)
      - Rich Schema: BreadcrumbList, ItemList (top labs), FAQPage
      - Internal linking grid (other categories in this city, same category in other cities)
    """
    page = get_object_or_404(SEOLandingPage, slug=slug, is_active=True)

    # 1. Fetch matching laboratories in this category and city
    cat = page.category
    city = page.city

    labs_qs = Branch.objects.filter(lab_city__iexact=city).select_related(
        "lab_state", "lab_country"
    )
    category_q = Q()
    if cat:
        category_q |= Q(categories=cat)
    if page.group_name:
        category_q |= Q(group_name__icontains=page.group_name)

    if category_q:
        labs_qs = labs_qs.filter(category_q)

    labs_qs = labs_qs.distinct().order_by("-is_active", "-created_at")

    tier_limit = get_top_count_tier(page.lab_count) or 10
    top_labs = list(labs_qs[:tier_limit])

    # Record real search impressions for labs shown on this SEO ranking page
    from apps.labs.analytics import record_search_impressions
    record_search_impressions(
        request,
        top_labs,
        query=page.h1_heading or f"{page.display_category} labs in {city}",
        channel="category_city",
        buyer_city=city,
    )

    # Top 3 labs of the same location (city), ranked by verified rating & review count
    location_top_labs = list(
        Branch.objects.filter(lab_city__iexact=city, is_active=True)
        .select_related("lab_state", "lab_country")
        .annotate(
            avg_rating=Avg(
                "reviews__overall_rating",
                filter=Q(reviews__is_approved=True, reviews__is_hidden_by_lab=False),
            ),
            review_cnt=Count(
                "reviews",
                filter=Q(reviews__is_approved=True, reviews__is_hidden_by_lab=False),
                distinct=True,
            ),
        )
        .order_by(
            F("avg_rating").desc(nulls_last=True),
            "-review_cnt",
            "-created_at",
        )[:3]
    )

    labs_data, editor_picks, filter_pills = _build_explorer_data(
        top_labs,
        city=city,
        display_category=page.display_category,
        location_top_labs=location_top_labs,
    )

    # 2. Build Structured Data (JSON-LD)
    # A. BreadcrumbList Schema
    breadcrumbs_schema = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": 1,
                "name": "Home",
                "item": request.build_absolute_uri("/"),
            },
            {
                "@type": "ListItem",
                "position": 2,
                "name": f"Labs in {city}",
                "item": request.build_absolute_uri(f"/search-lab/?q={city}"),
            },
            {
                "@type": "ListItem",
                "position": 3,
                "name": page.h1_heading,
                "item": request.build_absolute_uri(page.get_absolute_url()),
            },
        ],
    }

    # B. ItemList Schema (Top Laboratories)
    item_list_schema = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": page.h1_heading,
        "description": page.meta_description,
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": idx + 1,
                "name": getattr(lab, "lab_name", "") or str(lab.pk),
                "url": request.build_absolute_uri(lab.get_absolute_url()),
                "address": {
                    "@type": "PostalAddress",
                    "streetAddress": lab.lab_address or "",
                    "addressLocality": lab.lab_city or city,
                    "postalCode": lab.lab_pincode or "",
                    "addressCountry": "IN",
                },
            }
            for idx, lab in enumerate(top_labs)
        ],
    }

    # C. FAQPage Schema
    faq_items = []
    for faq in page.faq_schema or []:
        q = faq.get("question")
        a = faq.get("answer")
        if q and a:
            faq_items.append({
                "@type": "Question",
                "name": q,
                "acceptedAnswer": {
                    "@type": "Answer",
                    "text": a,
                },
            })

    faq_schema_ld = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": faq_items,
    } if faq_items else None

    # 3. Internal Linking Grid
    other_pages_in_city = (
        SEOLandingPage.objects.filter(city__iexact=city, is_active=True)
        .exclude(pk=page.pk)
        .select_related("category")[:8]
    )

    if page.category:
        same_category_other_cities = (
            SEOLandingPage.objects.filter(category=page.category, is_active=True)
            .exclude(pk=page.pk)
            .order_by("-lab_count")[:8]
        )
    elif page.group_name:
        same_category_other_cities = (
            SEOLandingPage.objects.filter(group_name=page.group_name, is_active=True)
            .exclude(pk=page.pk)
            .order_by("-lab_count")[:8]
        )
    else:
        same_category_other_cities = []

    context = {
        "page": page,
        "display_category": page.display_category,
        "top_labs": top_labs,
        "labs_data": labs_data,
        "editor_picks": editor_picks,
        "filter_pills": filter_pills,
        "initial_lab": labs_data[0] if labs_data else None,
        "breadcrumbs_schema_json": json.dumps(breadcrumbs_schema),
        "item_list_schema_json": json.dumps(item_list_schema),
        "faq_schema_json": json.dumps(faq_schema_ld) if faq_schema_ld else None,
        "other_pages_in_city": other_pages_in_city,
        "same_category_other_cities": same_category_other_cities,
        "city": city,
        "category": cat,
    }
    return render(request, "seo/landing_page.html", context)
