# SEO Landing Page — Section-Wise Functionality Guide

This document explains the section-by-section functionality, backend queries, data sources, and frontend interactions for the programmatic SEO landing page (e.g., `/labs/top-50-calibration-labs-in-bengaluru/`).

## Key Files

| Layer | File | Purpose |
| --- | --- | --- |
| URL Route | `apps/seo/urls.py` | Maps `/labs/<slug:slug>/` to `seo_landing_page_view` (`name="seo_landing_page"`). |
| View & Data Builder | `apps/seo/views.py` | Queries matching labs, location top 3 picks, batch-enriches lab dossiers, builds JSON-LD schemas, and prepares internal links. |
| Template | `templates/seo/landing_page.html` | Renders all page sections, JSON-LD scripts, and client-side explorer/compare JavaScript. |
| Stylesheet | `static/css/seo-landing.css` | Dedicated styling matching `figma-screens/top_testing_labs.png`. |
| Models | `apps/seo/models.py` | `SEOLandingPage` and `SEOTemplate` storing slug, headings, meta tags, FAQ schema, and lab counts. |

---

## Section 0: `<head>` Meta Tags & JSON-LD Structured Data

- **Template:** `templates/seo/landing_page.html` (`{% block extra_head %}`)
- **View:** `seo_landing_page_view()` in `apps/seo/views.py`
- **What it does:**
  - Outputs SEO `<title>`, `<meta name="description">`, `<meta name="keywords">`, `<link rel="canonical">`, and Open Graph tags (`og:title`, `og:description`, `og:type`, `og:url`).
  - Injects three Google-compliant JSON-LD `<script type="application/ld+json">` blocks:
    1. **`BreadcrumbList`** (`breadcrumbs_schema_json`): `Home` → `Labs in <City>` → `<Page H1>`.
    2. **`ItemList`** (`item_list_schema_json`): Ranked list of all `top_labs` shown on the page with `name`, canonical `url`, and `PostalAddress`.
    3. **`FAQPage`** (`faq_schema_json`): Rendered whenever `page.faq_schema` contains Q&A entries.

---

## Section 1: Hero Band, Breadcrumb & Dynamic Filter Pills

- **Template:** `.seo-hero-band` in `templates/seo/landing_page.html`
- **View:** `filter_pills` built in `_build_explorer_data()` (`apps/seo/views.py`)
- **What it displays:**
  - **Breadcrumb Trail:** `HOME › TESTING LABS › INDIA › <CITY>` linking to `/` and `{% url 'search-lab' %}`.
  - **H1 Heading & Intro:** `page.h1_heading` and `page.intro_content` (with a clean fallback subtitle if `intro_content` is empty).
  - **Hero Illustration:** Right-side artwork (`static/images/accredited_lab_testing.png`).
  - **Dynamic Filter Pill Bar (`#seoFilterBar`):**
    - Always starts with **`All Top <N>`** (active by default in dark teal `#033931`).
    - Dynamically includes only pills that match at least one lab on the page:
      - `NABL Accredited` (`nabl`)
      - `BIS Approved` (`bis`)
      - `On-Site / Mobile Testing` (`onsite`)
      - `Client Reviewed` (`reviewed`)
      - Up to 3 most common disciplines from `Branch.discipline_name` (capped at 6 total pills).
- **Frontend Interaction:**
  - Clicking a pill filters the **Interactive Lab Explorer** list client-side without reloading the page and updates the `N labs shown` counter. If the currently selected lab is filtered out, the first visible lab is automatically selected in the right-hand dossier.

---

## Section 2: Editor's Top 3 Picks (Same Location)

- **Template:** `.seo-picks-section` in `templates/seo/landing_page.html`
- **View:** `location_top_labs` query in `seo_landing_page_view()` (`apps/seo/views.py`)
- **Data Source & Ranking:**
  - Queries **all active labs in the same city (`Branch.objects.filter(lab_city__iexact=city, is_active=True)`)**, regardless of category.
  - Annotates each lab with:
    - `avg_rating`: `Avg("reviews__overall_rating")` over approved, non-hidden `LabReview` records.
    - `review_cnt`: `Count("reviews", distinct=True)` over approved, non-hidden `LabReview` records.
  - Orders by `avg_rating DESC NULLS LAST`, `review_cnt DESC`, and `created_at DESC`, taking the top 3 (`[:3]`).
  - Falls back to `top_labs[:3]` only if `location_top_labs` is empty.
- **Visual Themes:**
  - **Pick #1:** Dark teal featured card (`#033931`) with yellow badge `#1 OVERALL LEADER`.
  - **Pick #2:** White card with soft mint badge `#2 TOP RATED IN <CITY>`.
  - **Pick #3:** White card with soft amber badge `#3 VERIFIED SPECIALIST`.
  - Each card shows star rating + review count, lab name, short location, accreditations, discipline/scope highlight, and `Inspect →`.
- **Frontend Interaction:**
  - Serialized into `#seo-picks-json` and merged into `labById`.
  - Clicking any pick card smoothly scrolls to `#seoExplorerSection` and loads that lab's full dossier into the right-hand Inspector panel:
    - If the lab is also in the category's explorer list, its row is highlighted (and filters reset to `All` if needed).
    - If the lab belongs to another category in the same city, its dossier is still rendered directly in the Inspector panel without losing the explorer list.

---

## Section 3: Interactive Lab Explorer (Split Ranked List + Sticky Dossier)

- **Template:** `.seo-explorer-section` in `templates/seo/landing_page.html`
- **View:** `top_labs` query + `_build_explorer_data()` in `apps/seo/views.py`
- **Data Query & Batch Enrichment (Zero N+1 Queries):**
  - Fetches matching category + city labs up to `tier_limit = get_top_count_tier(page.lab_count) or 10` (strictly aligned with allowed tiers `3, 5, 10, 20, 50`).
  - Batch-fetches related data across all displayed labs in 4 queries:
    1. `Accreditation` (`active=True`) → accreditation labels.
    2. `BranchItem` (`is_public=True`) → up to 6 `is_number` standards per lab + minimum `complete_test_charges`.
    3. `TestingPackage` (`is_active=True, price__gt=0`) → fallback minimum package price.
    4. `LabReview` (`is_approved=True, is_hidden_by_lab=False`) → average rating, verified review count, and top review quote/author.

### 3A. Explorer Header & Sort Controls
- Displays live count (`#seoShownCount` labs shown).
- **Sort Dropdown (`#seoSortSelect`):**
  - `Sort: LabFinder Rank` (default rank order)
  - `Sort: Highest Rated` (sorted by `rating` descending, then rank)
  - `Sort: Name (A–Z)` (alphabetical by lab name)

### 3B. Left Column — Ranked Lab List (`#seoLabList`)
- Scrollable list (`max-height: 760px`) where each row shows:
  - Rank badge (`#1`, `#2`, ...) — turns solid `#033931` when selected.
  - Lab name + green verified SVG badge (when `NABL_code`, `BIS_code`, or `is_active` is set).
  - Meta line: `★ Rating · Turnaround · Starting Cost`.
  - `+ Compare` / `✓ Added` toggle button.
- Supports both mouse click and keyboard navigation (`Enter` / `Space`).

### 3C. Right Column — Sticky Lab Dossier Inspector (`#seoDossierPanel`)
- Stays pinned (`position: sticky; top: 92px;`) while browsing the left list.
- Displays full details for the selected lab:
  1. **Identity Header:** Lab logo (`Branch.lab_logo`) or 2-letter monogram (`_lab_initials`), yellow `RANK #N IN <CITY>` pill, lab name, address/location line, and right-aligned rating score + review label.
  2. **Summary Description:** `Branch.description` or an auto-generated scope summary for the lab's disciplines and city.
  3. **4-Box Metrics Grid:**
     - **Turnaround:** From `category_data["turnaround_time"]` / `["tat"]`, or `Standard TAT`.
     - **Starting Cost:** Lowest price from `BranchItem.complete_test_charges` or `TestingPackage.price` (formatted `₹X,XXX+`), or `On Quote`.
     - **Sample Pickup:** Derived from `mobile_facility`, `site_facility`, and `permanent_facility` (`Mobile & Lab`, `Lab & On-Site`, `On-Site Testing`, or `Drop / Courier`).
     - **Experience:** Calculated from `establishment_year` / `establishment_date` (`N+ yrs`), or `Verified`.
  4. **Verified Accreditations & Popular Standards Covered:**
     - Mint chips for `NABL`, `BIS`, `Branch.standard`, and active `Accreditation` records (defaults to `ISO/IEC 17025`).
     - Slate chips for up to 6 public `BranchItem.is_number` standards (falls back to `discipline_name`, `group_name`, or `display_category`).
  5. **Warm Highlight & Feedback Box:**
     - Up to 3 checkmark highlight pills (e.g., `NABL Accredited`, `BIS Approved`, `On-Site Capability`, disciplines).
     - Displays the lab's highest-rated approved `LabReview.summary` + `display_name`, or a verified directory scope summary if no reviews exist yet.
  6. **Footer Action Buttons:**
     - `+ Add to Compare` (synced with the left list's `+ Compare` button).
     - `Full Profile` → links to `lab.get_absolute_url()` (`/lab-detail/<slug>/`).
     - `Request Quote` → links to `{% url 'enquiry_now' %}?lab_id=<lab.pk>`.

---

## Section 4: Floating Compare Tray & Side-by-Side Compare Modal

- **Template:** `#seoCompareTray` and `#seoCompareModal` in `templates/seo/landing_page.html`
- **What it does:**
  - Users can select up to **3 laboratories** via `+ Compare` (left list) or `+ Add to Compare` (dossier panel). Selecting a 4th replaces the oldest item.
  - A dark teal floating bottom tray slides into view showing removable pills for each selected lab, a **Compare Now** button, and a **Clear** button.
  - Clicking **Compare Now** opens a responsive modal comparing the selected labs side by side across:
    - Rating & verified review count
    - Turnaround, Starting Cost, Sample Pickup, Experience
    - Accreditations & Standards Covered
    - Direct `Profile` and `Request Quote` action buttons.

---

## Section 5: FAQ & Internal Linking Sections

- **Template:** `.seo-lower-sections` in `templates/seo/landing_page.html`
- **View:** `other_pages_in_city` and `same_category_other_cities` in `seo_landing_page_view()`
- **What it displays:**
  1. **Frequently Asked Questions:** Renders all items from `page.faq_schema` (matching the `FAQPage` JSON-LD block in `<head>`).
  2. **Other Popular Testing Categories in `<City>`:** Up to 8 active `SEOLandingPage` links in the same city (excluding the current page).
  3. **`<Category>` Testing Laboratories in Other Cities:** Up to 8 active `SEOLandingPage` links for the same category/group in other cities, ordered by `-lab_count`.
