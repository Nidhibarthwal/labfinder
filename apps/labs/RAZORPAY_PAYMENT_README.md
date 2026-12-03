# Razorpay Payment Gateway — Promotional Plans & Add-ons Guide

This document describes the Razorpay Standard Checkout integration used in the Lab Portal **Settings → Plan & Billing** section (`templates/accounts/includes/_lp_settings.html`) for purchasing **Promotional Plans** (Growth / Pro) and **Promotional Add-ons**.

---

## 1. Key Files

| Layer | File | Purpose |
| --- | --- | --- |
| Configuration | `config/settings.py` | Loads `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` from `.env`. |
| URL Routes | `apps/labs/urls.py` | Registers the Razorpay order creation endpoint alongside plan & add-on activation endpoints. |
| Views & Verification | `apps/labs/views.py` | `_create_razorpay_order()`, `_verify_razorpay_payment()`, `CreateRazorpayOrderView`, `PurchasePromotionalPlanView`, `PurchasePromotionalAddonView`. |
| Models | `apps/labs/models.py` | Stores verified Razorpay payment IDs in `LabPlanSubscription.payment_reference` and `LabAddonPurchase.payment_reference`. |
| Frontend Checkout | `templates/accounts/includes/_lp_settings.html` | Loads Razorpay `checkout.js` and runs `initiateRazorpayCheckout()` for Growth, Pro, and Add-on forms. |

---

## 2. Environment Setup

Add your Razorpay API credentials to `.env` (never commit `.env` to Git):

```env
# Test mode (use while developing / QA)
RAZORPAY_KEY_ID=rzp_test_xxxxxxxxxxxx
RAZORPAY_KEY_SECRET=xxxxxxxxxxxxxxxxxxxx

# Live mode (production)
# RAZORPAY_KEY_ID=rzp_live_xxxxxxxxxxxx
# RAZORPAY_KEY_SECRET=xxxxxxxxxxxxxxxxxxxx
```

> **Note:** Restart the Django server after updating `.env`. If either key is missing, the order endpoint returns a clear `400` JSON error instead of silently activating a paid plan.

---

## 3. End-to-End Payment Flow

```text
User submits Growth / Pro / Add-on form
        │
        ▼
1. POST /api/promotional/razorpay/create-order/
   - Authenticated lab resolved via get_current_branch(request)
   - Authoritative price read from PromotionalPlan / PromotionalAddon DB
   - Server calls Razorpay Orders API (POST https://api.razorpay.com/v1/orders)
   - Pending order metadata saved in request.session["pending_razorpay_order"]
   - Returns { key_id, order_id, amount (paise), currency: "INR", prefill }
        │
        ▼
2. Razorpay Checkout Modal (checkout.js)
   - Opens with LabFinder360 branding (#033931), prefilled lab name/email/mobile
   - User completes payment (Card / UPI / Netbanking / Wallet)
   - Razorpay returns { razorpay_order_id, razorpay_payment_id, razorpay_signature }
        │
        ▼
3. POST /api/promotional/subscribe/  (or /api/promotional/addon-purchase/)
   - Submits full form data (documents, banners, targeting) + Razorpay fields
   - Server verifies session order binding + HMAC-SHA256 signature
   - Saves payment_reference = razorpay_payment_id
   - Activates LabPlanSubscription or LabAddonPurchase & clears session order
   - Reloads Settings page showing active tier / expiry date
```

---

## 4. API Endpoints

### A. Create Razorpay Order
- **URL:** `POST /api/promotional/razorpay/create-order/`
- **Route Name:** `create-promotional-razorpay-order`
- **View:** `CreateRazorpayOrderView` (`apps/labs/views.py`)
- **POST Parameters:**
  - `item_type`: `"plan"` or `"addon"`
  - `plan_slug`: required when `item_type="plan"` (e.g., `"growth"`, `"pro"`)
  - `addon_code`: required when `item_type="addon"`
- **Success Response (`200`):**
  ```json
  {
    "status": "success",
    "key_id": "rzp_test_...",
    "order_id": "order_...",
    "amount": 499900,
    "currency": "INR",
    "name": "LabFinder360",
    "description": "Verified Lab (Growth) (30 Days)",
    "prefill": {
      "name": "Lab Name",
      "email": "lab@example.com",
      "contact": "9876543210"
    }
  }
  ```
- **Free Plan Response (`200`):** Returns `{"status": "free", "message": "No payment required for free plan."}` and bypasses Razorpay checkout.

### B. Activate Promotional Plan
- **URL:** `POST /api/promotional/subscribe/`
- **Route Name:** `purchase-promotional-plan`
- **View:** `PurchasePromotionalPlanView`
- **Required Payment Fields (when `plan.base_price > 0`):**
  - `razorpay_order_id`
  - `razorpay_payment_id`
  - `razorpay_signature`
- **Effect:** Verifies payment, creates `LabPlanSubscription` with `payment_status="paid"` and `payment_reference=razorpay_payment_id`, saves uploaded verification documents & banners, and calls `subscription.activate_subscription()`.

### C. Activate Promotional Add-on
- **URL:** `POST /api/promotional/addon-purchase/`
- **Route Name:** `purchase-promotional-addon`
- **View:** `PurchasePromotionalAddonView`
- **Required Payment Fields (when `addon.base_price > 0`):**
  - `razorpay_order_id`
  - `razorpay_payment_id`
  - `razorpay_signature`
- **Effect:** Verifies payment, creates `LabAddonPurchase` with `status="active"`, `starts_at`, `expires_at`, and `payment_reference=razorpay_payment_id`.

---

## 5. Security Guarantees

1. **Server-Side Pricing Only:** Order amounts are always computed from `PromotionalPlan.base_price` or `PromotionalAddon.base_price` on the server — client-side prices are never trusted.
2. **HMAC-SHA256 Signature Verification:** `_verify_razorpay_payment()` recomputes `HMAC_SHA256(RAZORPAY_KEY_SECRET, "{order_id}|{payment_id}")` and compares it with `hmac.compare_digest()`.
3. **Session Order Binding:** `request.session["pending_razorpay_order"]` binds `order_id`, `lab_id`, `item_type`, `item_code`, and `amount_paise` so a valid payment for a lower-priced item cannot be replayed to activate a higher-priced plan.
4. **No Extra SDK Dependency:** Uses Python's standard `hmac`/`hashlib` and `requests` (already installed in `venv`) to call Razorpay's official REST Orders API with `payment_capture=1`.

---

## 6. Testing Checklist (Razorpay Test Mode)

1. Set `RAZORPAY_KEY_ID=rzp_test_...` and `RAZORPAY_KEY_SECRET=...` in `.env` and restart the server.
2. Log in as a laboratory account and open **Dashboard → Settings → Plan & Billing**.
3. Click **Upgrade Plan** → select **Growth** or **Pro** → fill required fields → click **Pay ₹... & Activate**:
   - Confirm Razorpay Checkout modal opens with the exact INR amount and prefilled lab details.
   - Complete test payment using Razorpay test UPI (`success@razorpay`) or test card.
   - Confirm the page reloads with the active plan badge and expiry date, and `LabPlanSubscription.payment_reference` stores `pay_...`.
4. Click **Promotional Add-ons** → book an add-on → verify Razorpay Checkout completes and `LabAddonPurchase.payment_reference` stores `pay_...`.
5. Dismiss the Razorpay modal mid-payment and verify the submit button re-enables cleanly without activating the plan.
