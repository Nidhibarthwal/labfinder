import hashlib
import hmac
import uuid
from decimal import Decimal
from pathlib import Path
import requests
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from django.conf import settings
from django.http import FileResponse, JsonResponse, Http404, HttpResponsePermanentRedirect
from django.utils import timezone
from rest_framework.generics import ListAPIView
from apps.labs.models import (
    LabWebPage, ProductService, Accreditation, Branch, BranchItem, TestingPackage,
    PromotionalPlan, PromotionalAddon, LabPlanSubscription, LabPromotionBanner, LabAddonPurchase
)
from apps.labs.serializers import LabMenuTreeSerializer
from django.shortcuts import get_object_or_404, render
from django.views import View
from django.db.models import Q, Avg, Count
from apps.enquiries.models import LabReview, ReviewCategory
from apps.utility.models import AccreditationMaster
from django.urls import reverse


class LabNavigationMenuAPIView(ListAPIView):
    """Endpoint for rendering website navigation menus for a given logged-in lab."""
    serializer_class = LabMenuTreeSerializer

    def get_queryset(self):
        branch_id = self.kwargs.get('branch_id')
        return LabWebPage.objects.filter(
            lab_id=branch_id, 
            parent__isnull=True, 
            is_active=True
        ).prefetch_related('submenus')


class LabDetailView(View):

    def get(self, request, *args, **kwargs):
        slug = self.kwargs.get("slug")
        branch_id = self.kwargs.get("id") or self.kwargs.get("pk")
        branch = None

        if branch_id:
            branch = get_object_or_404(Branch, pk=branch_id)
            if branch.slug:
                return HttpResponsePermanentRedirect(branch.get_absolute_url())
        elif slug:
            branch = Branch.objects.filter(slug=slug).first()
            if not branch:
                try:
                    uuid_val = uuid.UUID(str(slug))
                    branch = Branch.objects.filter(pk=uuid_val).first()
                    if branch and branch.slug:
                        return HttpResponsePermanentRedirect(branch.get_absolute_url())
                except (ValueError, AttributeError):
                    pass
            if not branch:
                raise Http404("Laboratory not found.")
        else:
            raise Http404("Laboratory not found.")

        # 1. Active certificates
        accreditations = Accreditation.objects.filter(
            lab=branch, active=True
        ).select_related("accred")

        # 2. Accreditation masters
        accreditation_masters = (
            AccreditationMaster.objects.filter(
                accreditation__lab=branch, accreditation__active=True
            )
            .distinct()
            .order_by("order", "name")
        )

        # Services
        product_services = (            
            ProductService.objects.filter(
                lab=branch, is_active=True
                )
                .distinct()
        )

        # 3. Scopes
        scopes = (
            BranchItem.objects.filter(
                lab=branch, is_deleted=False, is_disable=False
            )
            .select_related("service_category", "unit")
            .prefetch_related(
                "test_type",
                "certificate__accred",  # direct certificates on scope if any
                "facility_scope__certificate__accred",  # facility-level certificates
            )
            .order_by("sort_order")
        )

        # 4. Scope departments
        scope_departments = []
        seen_dept_ids = set()
        for scope in scopes:
            for dept in scope.test_type.all():
                if dept.id not in seen_dept_ids:
                    seen_dept_ids.add(dept.id)
                    scope_departments.append(dept)

        # 5. Approved Reviews for this lab (excluding reviews hidden by lab)
        approved_reviews = (
            LabReview.objects.filter(
                lab=branch, is_approved=True, is_hidden_by_lab=False
            )
            .select_related("user")
            .prefetch_related("category_ratings__category")
            .order_by("-created_at")
        )

        reviews_count = approved_reviews.count()
        overall_avg = (
            approved_reviews.aggregate(Avg("overall_rating"))[
                "overall_rating__avg"
            ]
            or 0.0
        )

        # 6. Dynamic Review Category Counts from LabReviewCategoryRating
        # Annotate active ReviewCategory records with count of ratings belonging to approved, non-hidden reviews of this lab
        review_categories = (
            ReviewCategory.objects.filter(is_active=True)
            .annotate(
                rating_count=Count(
                    "labreviewcategoryrating",
                    filter=Q(
                        labreviewcategoryrating__review__lab=branch,
                        labreviewcategoryrating__review__is_approved=True,
                        labreviewcategoryrating__review__is_hidden_by_lab=False,
                    ),
                )
            )
            .order_by("sort_order", "name")
        )

        positive_categories = []
        negative_categories = []
        for cat in review_categories:
            display_count = cat.rating_count if cat.rating_count > 0 else 0
            item = {
                "pk": cat.pk,
                "name": cat.name,
                "count": display_count,
                "review_type": cat.review_type,
            }
            if cat.review_type == "positive":
                positive_categories.append(item)
            else:
                negative_categories.append(item)

        positive_categories.sort(key=lambda x: x["count"], reverse=True)
        negative_categories.sort(key=lambda x: x["count"], reverse=True)

        # 7. Dynamic Star Rating Histogram Breakdown (1 to 5 stars)
        rating_histogram = []
        if reviews_count > 0:
            for star in range(5, 0, -1):
                # Count reviews falling into integer score brackets (e.g., 4.5 - 5.0 for 5 star)
                if star == 5:
                    count = approved_reviews.filter(
                        overall_rating__gte=4.5
                    ).count()
                elif star == 1:
                    count = approved_reviews.filter(
                        overall_rating__lt=1.5
                    ).count()
                else:
                    count = approved_reviews.filter(
                        overall_rating__gte=star - 0.5,
                        overall_rating__lt=star + 0.5,
                    ).count()

                percentage = round((count / reviews_count) * 100, 1)
                rating_histogram.append(
                    {"star": star, "count": count, "percentage": percentage}
                )
        else:
            default_dist = [(5, 72.0), (4, 22.0), (3, 15.0), (2, 8.0), (1, 5.0)]
            for star, pct in default_dist:
                rating_histogram.append({"star": star, "count": 0, "percentage": pct})

        # Packages
        packages = (
            TestingPackage.objects.filter(
                lab=branch, is_active=True
            ).prefetch_related("package_items", "products")
        )

        tests_completed_count = ""
        if scopes.exists():
            tests_completed_count = f"{scopes.count()}+"

        avg_turnaround = ""
        response_rate = ""

        # Ad-free profile check: Hide competitor ads / other labs if active plan has hide_competitor_ads
        # if branch.has_ad_free_profile:
        #     other_labs = Branch.objects.none()
        # else:
            # Other labs: prefer same city; if no matching city labs, fall back to same state
        base_other_qs = (
            Branch.objects.filter(is_active=True)
            .exclude(pk=branch.pk)
            .annotate(
                avg_rating=Avg(
                    "reviews__overall_rating",
                    filter=Q(reviews__is_approved=True),
                )
            )
            .select_related("lab_state")
            .prefetch_related("branch_accreditation__accred")
            .order_by("-avg_rating", "lab_name")
        )

        other_labs = []
        branch_city = (branch.lab_city or "").strip()
        if branch_city:
            other_labs = list(base_other_qs.filter(lab_city__iexact=branch_city)[:4])

        if not other_labs and branch.lab_state_id:
            other_labs = list(base_other_qs.filter(lab_state_id=branch.lab_state_id)[:4])

        # Competitor Targeting Banner (Add-on 2: "Top banner on other labs profile, belonging to targeted category/country")
        competitor_banner = None
        if not branch.has_ad_free_profile:
            now = timezone.now()
            branch_country = branch.effective_country
            branch_category_ids = branch.get_category_ids()

            comp_qs = (
                LabAddonPurchase.objects.filter(
                    addon__code="competitor_targeting",
                    status="active",
                    starts_at__lte=now,
                    expires_at__gte=now,
                )
                .exclude(lab=branch)
                .select_related("lab", "target_category", "target_country")
            )

            if branch_country:
                comp_qs = comp_qs.filter(
                    Q(target_country=branch_country)
                    | Q(target_country__isnull=True, lab__lab_country=branch_country)
                )

            if branch_category_ids:
                comp_qs = comp_qs.filter(
                    Q(target_category_id__in=branch_category_ids)
                    | Q(target_category__isnull=True)
                )

            # Up to 3 rotating slots per category, pick randomly
            competitor_banner = comp_qs.order_by("?").first()

        # Active promotional subscription & promotional assets
        active_sub = branch.active_promotional_subscription
        carousel_banners = list(active_sub.carousel_banners.filter(is_active=True).order_by('sort_order')) if active_sub else []

        context = {
            "branch": branch,
            "active_sub": active_sub,
            "competitor_banner": competitor_banner,
            "carousel_banners": carousel_banners,
            "accreditations": accreditations,
            "product_services": product_services,
            "packages": packages,
            "scopes": scopes,
            "scope_departments": scope_departments,
            "reviews": approved_reviews[:3],
            "all_reviews": approved_reviews,
            "reviews_count": reviews_count,
            "overall_avg": round(overall_avg, 1),
            "review_categories": review_categories,
            "positive_categories": positive_categories,
            "negative_categories": negative_categories,
            "rating_histogram": rating_histogram,
            "other_labs": other_labs,
            "tests_completed_count": tests_completed_count,
            "avg_turnaround": avg_turnaround,
            "response_rate": response_rate,
        }

        # Record real profile_view analytics event (non-blocking)
        from apps.labs.analytics import record_profile_view
        record_profile_view(request, branch)

        return render(request, "labs/lab-detail.html", context=context)


@method_decorator(csrf_exempt, name="dispatch")
class TrackLabAnalyticsEventView(View):
    """
    Lightweight POST beacon endpoint for client-side lab profile analytics:
    - scope_click (clicking a test scope / accreditation / certificate)
    - quote_open (clicking Request Quote / Call / WhatsApp CTA)
    - engagement (time spent on profile sent via navigator.sendBeacon on pagehide)
    """
    def post(self, request, *args, **kwargs):
        import json
        from apps.labs.models import LabAnalyticsEvent
        from apps.labs.analytics import _ensure_session_key, _detect_channel_and_query, _detect_buyer_city

        payload = {}
        if request.content_type and "application/json" in request.content_type:
            try:
                payload = json.loads(request.body.decode("utf-8") or "{}")
            except Exception:
                payload = {}
        else:
            payload = request.POST

        lab_id = (payload.get("lab_id") or "").strip()
        event_type = (payload.get("event_type") or "").strip()
        if not lab_id or event_type not in ("scope_click", "quote_open", "engagement"):
            return JsonResponse({"status": "ignored"}, status=200)

        branch = Branch.objects.filter(pk=lab_id).first()
        if not branch:
            return JsonResponse({"status": "ignored"}, status=200)

        # Ignore self-views by the lab owner
        if request.user.is_authenticated and getattr(request.user, "lab_user", None) == branch:
            return JsonResponse({"status": "ignored"}, status=200)

        duration = None
        if event_type == "engagement":
            try:
                d_val = int(payload.get("duration_seconds") or 0)
                if 1 <= d_val <= 3600:
                    duration = d_val
                else:
                    return JsonResponse({"status": "ignored"}, status=200)
            except (TypeError, ValueError):
                return JsonResponse({"status": "ignored"}, status=200)

        channel, query = _detect_channel_and_query(request)
        buyer_city = _detect_buyer_city(request, fallback_city=branch.lab_city or "")
        LabAnalyticsEvent.objects.create(
            lab=branch,
            event_type=event_type,
            session_key=_ensure_session_key(request),
            search_query=query,
            channel=channel,
            buyer_city=buyer_city,
            duration_seconds=duration,
        )
        return JsonResponse({"status": "ok"})


def _get_razorpay_credentials():
    key_id = (getattr(settings, "RAZORPAY_KEY_ID", "") or "").strip()
    key_secret = (getattr(settings, "RAZORPAY_KEY_SECRET", "") or "").strip()
    return key_id, key_secret


def _create_razorpay_order(amount_inr, receipt: str, notes: dict = None) -> dict:
    key_id, key_secret = _get_razorpay_credentials()
    if not key_id or not key_secret:
        raise ValueError(
            "Razorpay payment gateway is not configured yet. Please set RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET in .env."
        )

    amount_paise = int((Decimal(str(amount_inr)) * Decimal("100")).quantize(Decimal("1")))
    if amount_paise <= 0:
        raise ValueError("Order amount must be greater than zero.")

    payload = {
        "amount": amount_paise,
        "currency": "INR",
        "receipt": str(receipt)[:40],
        "payment_capture": 1,
        "notes": notes or {},
    }
    resp = requests.post(
        "https://api.razorpay.com/v1/orders",
        auth=(key_id, key_secret),
        json=payload,
        timeout=15,
    )
    if resp.status_code not in (200, 201):
        try:
            err_msg = resp.json().get("error", {}).get("description") or resp.text
        except Exception:
            err_msg = resp.text
        raise ValueError(f"Razorpay order creation failed: {err_msg}")

    data = resp.json()
    return {
        "order_id": data["id"],
        "amount": data["amount"],
        "currency": data.get("currency", "INR"),
        "key_id": key_id,
    }


def _verify_razorpay_payment(request, lab, item_type: str, item_code: str, expected_amount_inr):
    """
    Verifies Razorpay HMAC-SHA256 signature and ensures the payment matches
    the pending session order for this lab & item.
    Returns (payment_id, error_message).
    """
    order_id = (request.POST.get("razorpay_order_id") or "").strip()
    payment_id = (request.POST.get("razorpay_payment_id") or "").strip()
    signature = (request.POST.get("razorpay_signature") or "").strip()

    if not (order_id and payment_id and signature):
        return None, "Payment verification failed: missing Razorpay payment details."

    key_id, key_secret = _get_razorpay_credentials()
    if not key_id or not key_secret:
        return None, "Razorpay payment gateway is not configured on the server."

    pending = request.session.get("pending_razorpay_order") or {}
    expected_paise = int((Decimal(str(expected_amount_inr)) * Decimal("100")).quantize(Decimal("1")))
    if (
        pending.get("order_id") != order_id
        or pending.get("lab_id") != str(lab.pk)
        or pending.get("item_type") != item_type
        or pending.get("item_code") != item_code
        or int(pending.get("amount_paise") or 0) != expected_paise
    ):
        return None, "Payment order mismatch or expired session. Please retry payment."

    expected_sig = hmac.new(
        key_secret.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(expected_sig, signature):
        return None, "Invalid Razorpay payment signature."

    return payment_id, None


class CreateRazorpayOrderView(View):
    """
    Creates a server-side Razorpay Order for a Promotional Plan (Growth / Pro)
    or a Promotional Add-on, returning order details for Razorpay Checkout.js.
    """
    def post(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"status": "error", "message": "Please log in to continue."}, status=401)

        from apps.accounts.views import get_current_branch
        lab = get_current_branch(request)
        if not lab:
            lab = Branch.objects.filter(user=request.user).first()
            if not lab and request.user.email:
                lab = Branch.objects.filter(contact_email__iexact=request.user.email).first()
        if not lab:
            return JsonResponse({"status": "error", "message": "Laboratory profile not found for this account."}, status=404)

        item_type = (request.POST.get("item_type") or "plan").strip().lower()
        if item_type == "addon":
            addon_code = (request.POST.get("addon_code") or "").strip()
            if not addon_code:
                return JsonResponse({"status": "error", "message": "Add-on code is required."}, status=400)
            addon = get_object_or_404(PromotionalAddon, code=addon_code, is_active=True)
            amount_inr = addon.base_price
            item_code = addon.code
            description = f"{addon.name} ({addon.duration_days} Days)"
            receipt = f"addon_{str(lab.pk)[:8]}_{int(timezone.now().timestamp())}"
        else:
            item_type = "plan"
            plan_slug = (request.POST.get("plan_slug") or "").strip()
            if not plan_slug:
                return JsonResponse({"status": "error", "message": "Promotional plan slug is required."}, status=400)
            plan = get_object_or_404(PromotionalPlan, slug=plan_slug, is_active=True)
            amount_inr = plan.base_price
            item_code = plan.slug
            description = f"{plan.name} ({plan.billing_period_days} Days)"
            receipt = f"plan_{str(lab.pk)[:8]}_{int(timezone.now().timestamp())}"

        if Decimal(str(amount_inr)) <= 0:
            return JsonResponse({"status": "free", "message": "No payment required for free plan."})

        try:
            order_info = _create_razorpay_order(
                amount_inr=amount_inr,
                receipt=receipt,
                notes={
                    "lab_id": str(lab.pk),
                    "lab_name": (lab.lab_name or "")[:80],
                    "item_type": item_type,
                    "item_code": item_code,
                },
            )
        except Exception as exc:
            return JsonResponse({"status": "error", "message": str(exc)}, status=400)

        request.session["pending_razorpay_order"] = {
            "order_id": order_info["order_id"],
            "lab_id": str(lab.pk),
            "item_type": item_type,
            "item_code": item_code,
            "amount_paise": order_info["amount"],
        }
        request.session.modified = True

        return JsonResponse({
            "status": "success",
            "key_id": order_info["key_id"],
            "order_id": order_info["order_id"],
            "amount": order_info["amount"],
            "currency": order_info["currency"],
            "name": "LabFinder360",
            "description": description,
            "prefill": {
                "name": lab.lab_name or request.user.get_full_name() or "",
                "email": lab.contact_email or request.user.email or "",
                "contact": lab.contact_mobile or "",
            },
        })


class PurchasePromotionalPlanView(View):
    """
    Handles purchase and verification application for Promotional Plans:
    - Verified Lab (Growth): ₹4,999 / 30 Days, Priority Tier 2, GST/License verification, 1 Static Header Banner
    - Trusted Partner (Pro): ₹14,999 / 30 Days, Priority Tier 1, NABL/ISO verification, Carousel Banners + Video, Direct CTAs, Hide Reviews, Ad-free
    """
    def post(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"status": "error", "message": "Please log in to upgrade plan."}, status=401)

        from apps.accounts.views import get_current_branch
        lab = get_current_branch(request)
        if not lab:
            # Fallback to direct user ownership or email match
            lab = Branch.objects.filter(user=request.user).first()
            if not lab and request.user.email:
                lab = Branch.objects.filter(contact_email__iexact=request.user.email).first()

        if not lab:
            return JsonResponse({"status": "error", "message": "Laboratory profile not found for this account."}, status=404)

        plan_slug = request.POST.get("plan_slug", "").strip()
        if not plan_slug:
            return JsonResponse({"status": "error", "message": "Promotional plan slug is required."}, status=400)

        plan = get_object_or_404(PromotionalPlan, slug=plan_slug, is_active=True)

        payment_ref = None
        if Decimal(str(plan.base_price)) > 0:
            payment_ref, err = _verify_razorpay_payment(
                request, lab=lab, item_type="plan", item_code=plan.slug, expected_amount_inr=plan.base_price
            )
            if err:
                return JsonResponse({"status": "error", "message": err}, status=400)

        # Create or update subscription
        subscription = LabPlanSubscription(
            lab=lab,
            plan=plan,
            amount=plan.base_price,
            status='submitted',
            payment_status='paid',
            payment_reference=payment_ref,
        )

        # 1. Growth Plan fields
        if plan.slug in ('growth', 'pro'):
            gst_no = request.POST.get('gst_number', '').strip()
            lic_no = request.POST.get('license_number', '').strip()
            if gst_no:
                subscription.gst_number = gst_no
            if lic_no:
                subscription.license_number = lic_no
            if 'gst_license_document' in request.FILES:
                subscription.gst_license_document = request.FILES['gst_license_document']

            if 'static_header_banner' in request.FILES:
                subscription.static_header_banner = request.FILES['static_header_banner']
            static_link = request.POST.get('static_banner_link', '').strip()
            if static_link:
                subscription.static_banner_link = static_link

        # 2. Pro Plan fields
        if plan.slug == 'pro':
            nabl_no = request.POST.get('nabl_accreditation_number', '').strip()
            if nabl_no:
                subscription.nabl_accreditation_number = nabl_no
            if 'nabl_document' in request.FILES:
                subscription.nabl_document = request.FILES['nabl_document']

            iso_no = request.POST.get('iso_certification_number', '').strip()
            if iso_no:
                subscription.iso_certification_number = iso_no
            if 'iso_document' in request.FILES:
                subscription.iso_document = request.FILES['iso_document']

            video_url = request.POST.get('promotional_video_url', '').strip()
            if video_url:
                subscription.promotional_video_url = video_url

            direct_phone = request.POST.get('direct_phone', '').strip()
            if direct_phone:
                subscription.direct_phone = direct_phone

            whatsapp = request.POST.get('whatsapp_number', '').strip()
            if whatsapp:
                subscription.whatsapp_number = whatsapp

            instant_rfq_val = request.POST.get('enable_instant_rfq', 'true').lower()
            subscription.enable_instant_rfq = instant_rfq_val in ('true', '1', 'on')

            hide_reviews_val = request.POST.get('hide_reviews', 'false').lower()
            subscription.hide_reviews = hide_reviews_val in ('true', '1', 'on')

        # Set verification status
        if plan.slug == 'basic':
            subscription.verification_status = 'not_required'
        else:
            subscription.verification_status = 'approved'  # Auto-verify on purchase for immediate benefits

        # Activate the subscription
        subscription.save()
        subscription.activate_subscription()
        request.session.pop("pending_razorpay_order", None)

        # Save Carousel Banners for Pro Plan (up to 3)
        if plan.slug == 'pro':
            # Remove previous carousel banners for this subscription if updating
            subscription.carousel_banners.all().delete()
            for idx in range(1, 4):
                file_key = f'carousel_banner_{idx}'
                if file_key in request.FILES:
                    LabPromotionBanner.objects.create(
                        subscription=subscription,
                        image=request.FILES[file_key],
                        sort_order=idx,
                        is_active=True
                    )

        return JsonResponse({
            "status": "success",
            "message": f"Successfully activated {plan.name}! Your promotional features and badges are now live.",
            "plan_name": plan.name,
            "plan_slug": plan.slug,
            "amount": float(plan.base_price),
            "priority_tier": plan.get_priority_tier_level_display() if hasattr(plan, 'get_priority_tier_level_display') else f"Tier {plan.priority_tier_level}",
            "expires_at": subscription.expires_at.strftime("%d %b %Y") if subscription.expires_at else "Ongoing",
        })


class PurchasePromotionalAddonView(View):
    """
    Handles purchasing Promotional Add-ons:
    - Category Featured Lab Pin
    - Competitor Targeting
    - Home Page Listing
    """
    def post(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"status": "error", "message": "Please log in to purchase add-ons."}, status=401)

        from apps.accounts.views import get_current_branch
        from apps.samples_configurations.models import Category
        lab = get_current_branch(request) or Branch.objects.filter(user=request.user).first()
        if not lab:
            return JsonResponse({"status": "error", "message": "Laboratory profile not found."}, status=404)

        addon_code = request.POST.get("addon_code", "").strip()
        addon = get_object_or_404(PromotionalAddon, code=addon_code, is_active=True)

        payment_ref = None
        if Decimal(str(addon.base_price)) > 0:
            payment_ref, err = _verify_razorpay_payment(
                request, lab=lab, item_type="addon", item_code=addon.code, expected_amount_inr=addon.base_price
            )
            if err:
                return JsonResponse({"status": "error", "message": err}, status=400)

        target_cat_id = request.POST.get("target_category_id")
        target_category = Category.objects.filter(pk=target_cat_id).first() if target_cat_id else None

        # Country targeting: defaults to the purchasing lab's country
        target_country = lab.effective_country

        now = timezone.now()
        purchase = LabAddonPurchase.objects.create(
            lab=lab,
            addon=addon,
            target_category=target_category,
            target_country=target_country,
            banner_headline=request.POST.get("banner_headline", "").strip(),
            banner_link=request.POST.get("banner_link", "").strip() or lab.get_absolute_url(),
            price_paid=addon.base_price,
            status='active',
            starts_at=now,
            expires_at=now + timezone.timedelta(days=addon.duration_days),
            payment_reference=payment_ref,
        )
        request.session.pop("pending_razorpay_order", None)
        if 'banner_image' in request.FILES:
            purchase.banner_image = request.FILES['banner_image']
            purchase.save(update_fields=['banner_image'])

        return JsonResponse({
            "status": "success",
            "message": f"Successfully activated {addon.name} for {addon.duration_days} days!",
            "addon_name": addon.name,
            "price_paid": float(addon.base_price),
            "expires_at": purchase.expires_at.strftime("%d %b %Y")
        })


def _resolve_branch_by_slug_or_pk(slug):
    branch = Branch.objects.filter(slug=slug).first()
    if not branch:
        try:
            branch = Branch.objects.filter(pk=uuid.UUID(str(slug))).first()
        except (ValueError, AttributeError):
            pass
    if not branch:
        raise Http404("Laboratory not found.")
    return branch


class LabBadgeDownloadView(View):
    """Downloads the official Verified Laboratory Badge PNG."""

    def get(self, request, slug, *args, **kwargs):
        branch = _resolve_branch_by_slug_or_pk(slug)
        badge_path = Path(settings.BASE_DIR) / "static" / "images" / "verified-lab-badge.png"
        if not badge_path.is_file():
            raise Http404("Badge image not found.")
        filename = f"{branch.slug or 'labfinder360'}-verified-badge.png"
        return FileResponse(
            open(badge_path, "rb"),
            as_attachment=True,
            filename=filename,
            content_type="image/png",
        )


class LabBadgeEmbedView(View):
    """Renders the Verified Laboratory Badge embed code page with 1-click auto-copy."""

    def get(self, request, slug, *args, **kwargs):
        branch = _resolve_branch_by_slug_or_pk(slug)
        site_url = (getattr(settings, "SITE_BASE_URL", "") or request.build_absolute_uri("/")).rstrip("/")
        lab_profile_url = f"{site_url}{branch.get_absolute_url()}"
        badge_image_url = f"{site_url}/static/images/verified-lab-badge.png"
        embed_code = (
            f'<a href="{lab_profile_url}" target="_blank" rel="noopener">'
            f'<img src="{badge_image_url}" alt="Verified Laboratory on LabFinder360" width="180" />'
            f'</a>'
        )
        return render(
            request,
            "labs/badge_embed.html",
            {
                "branch": branch,
                "lab_profile_url": lab_profile_url,
                "badge_image_url": badge_image_url,
                "embed_code": embed_code,
                "badge_download_url": reverse("lab-badge-download", kwargs={"slug": branch.slug or str(branch.pk)}),
            },
        )



