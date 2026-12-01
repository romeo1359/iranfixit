from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID

from django.utils import timezone

from saas.services import public_schema_context


ZERO = Decimal("0")
ONE = Decimal("1")


def _looks_uuid(value):
    try:
        UUID(str(value))
        return True
    except (ValueError, TypeError, AttributeError):
        return False


def _money(value):
    return Decimal(value or 0).quantize(Decimal("0.01"))


def _percentile(values, percentile):
    if not values:
        return None
    values = sorted(Decimal(value) for value in values)
    if len(values) == 1:
        return values[0]
    position = (len(values) - 1) * Decimal(str(percentile))
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    fraction = position - lower
    return values[lower] + (values[upper] - values[lower]) * fraction


def _robust_stats(values, *, minimum_sample=5):
    """Return price statistics after removing extreme IQR outliers.

    Repair prices are naturally noisy. A plain average can jump sharply because
    of one board-replacement job, a data-entry mistake, or a premium part.  We
    therefore use the median as the centre and, once enough observations exist,
    remove only extreme values outside 1.5×IQR.  The raw range remains available
    for diagnostics but does not drive the recommendation.
    """
    raw = sorted(_money(value) for value in values if _money(value) > 0)
    if not raw:
        return {
            "count": 0,
            "raw_count": 0,
            "outliers_removed": 0,
            "min": None,
            "max": None,
            "avg": None,
            "p20": None,
            "median": None,
            "p80": None,
            "q25": None,
            "q75": None,
            "raw_min": None,
            "raw_max": None,
            "confidence": "low",
        }

    q25 = _percentile(raw, Decimal("0.25"))
    q75 = _percentile(raw, Decimal("0.75"))
    filtered = raw
    if len(raw) >= 8 and q25 is not None and q75 is not None:
        iqr = q75 - q25
        if iqr > 0:
            lower = max(ZERO, q25 - (Decimal("1.5") * iqr))
            upper = q75 + (Decimal("1.5") * iqr)
            candidate = [value for value in raw if lower <= value <= upper]
            # Never let aggressive cleaning destroy a small sample.
            if len(candidate) >= max(4, int(len(raw) * 0.60)):
                filtered = candidate

    count = len(filtered)
    avg = (sum(filtered, ZERO) / Decimal(count)).quantize(Decimal("0.01"))
    return {
        "count": count,
        "raw_count": len(raw),
        "outliers_removed": len(raw) - count,
        "min": min(filtered),
        "max": max(filtered),
        "avg": avg,
        "p20": _percentile(filtered, Decimal("0.20")),
        "median": _percentile(filtered, Decimal("0.50")),
        "p80": _percentile(filtered, Decimal("0.80")),
        "q25": _percentile(filtered, Decimal("0.25")),
        "q75": _percentile(filtered, Decimal("0.75")),
        "raw_min": min(raw),
        "raw_max": max(raw),
        "confidence": "high" if count >= minimum_sample else "low",
    }


def _observation_queryset(*, brand=None, model=None, issue=None, part_quality=None, province=None, city=None,
                          date_from=None, date_to=None, price_field="gross_price", customer_type=None):
    from saas.models import PlatformRepairObservation

    qs = PlatformRepairObservation.objects.filter(is_eligible=True, **{f"{price_field}__gt": 0})
    if customer_type == "customer":
        qs = qs.filter(is_colleague=False)
    elif customer_type == "colleague":
        qs = qs.filter(is_colleague=True)
    if brand:
        qs = qs.filter(canonical_brand__canonical_id=brand) if _looks_uuid(brand) else qs.filter(canonical_brand__canonical_key=brand)
    if model:
        qs = qs.filter(canonical_model__canonical_id=model) if _looks_uuid(model) else qs.filter(canonical_model__canonical_key=model)
    if issue:
        qs = qs.filter(canonical_issue__canonical_id=issue) if _looks_uuid(issue) else qs.filter(canonical_issue__canonical_key=issue)
    if part_quality:
        qs = qs.filter(part_quality=part_quality)
    if province:
        qs = qs.filter(province=province)
    if city:
        qs = qs.filter(city=city)
    if date_from:
        qs = qs.filter(occurred_at__gte=date_from)
    if date_to:
        qs = qs.filter(occurred_at__lte=date_to)
    return qs


def repair_price_statistics(*, brand=None, model=None, issue=None, part_quality=None, province=None, city=None,
                            date_from=None, date_to=None, minimum_sample=5, price_field="gross_price",
                            sample_limit=800, customer_type=None):
    """Robust cross-tenant price statistics with a bounded recent sample.

    ``count`` is the cleaned sample used by the estimator; ``raw_count`` is the
    number fetched before IQR cleaning. ``total_count`` reports all matching
    eligible observations, even when the bounded sample is used for latency.
    """
    with public_schema_context():
        qs = _observation_queryset(
            brand=brand, model=model, issue=issue, part_quality=part_quality,
            province=province, city=city, date_from=date_from, date_to=date_to,
            price_field=price_field, customer_type=customer_type,
        )
        total_count = qs.count()
        values = list(
            qs.order_by("-occurred_at", "-id").values_list(price_field, flat=True)[:max(20, int(sample_limit or 800))]
        )
        stats = _robust_stats(values, minimum_sample=minimum_sample)
        stats.update({
            "total_count": total_count,
            "date_from": date_from,
            "date_to": date_to,
            "sample_limit": sample_limit,
        })
        return stats


def _catalog_item_for(value, item_type):
    from saas.models import PlatformCatalogItem

    if not value:
        return None
    lookup = {"canonical_id": value} if _looks_uuid(value) else {"canonical_key": value}
    return PlatformCatalogItem.objects.filter(item_type=item_type, **lookup).select_related("parent").first()


def _confidence_score(stats, *, window_days=None, specificity="model"):
    if not stats or not stats.get("count") or not stats.get("median"):
        return 0
    count = int(stats["count"])
    median = Decimal(stats["median"] or 0)
    spread = Decimal(stats.get("p80") or median) - Decimal(stats.get("p20") or median)
    sample_score = min(45, round((count / 12) * 45))
    if window_days and window_days <= 365:
        recency_score = 20
    elif window_days and window_days <= 730:
        recency_score = 14
    else:
        recency_score = 8
    ratio = (spread / median) if median > 0 else Decimal("1")
    if ratio <= Decimal("0.25"):
        dispersion_score = 25
    elif ratio <= Decimal("0.45"):
        dispersion_score = 20
    elif ratio <= Decimal("0.70"):
        dispersion_score = 13
    else:
        dispersion_score = 6
    specificity_score = {"city": 10, "province": 8, "model": 7, "brand": 4, "issue": 2}.get(specificity, 2)
    return max(0, min(100, sample_score + recency_score + dispersion_score + specificity_score))


def _confidence_label(score):
    if score >= 78:
        return "high"
    if score >= 52:
        return "medium"
    return "low"


def _trend_signal(recent_stats, previous_stats):
    """Return a conservative market-trend adjustment.

    Iran's repair/parts market can move materially during a year, but applying
    the full recent/old ratio would overreact to short-lived shocks.  When both
    periods have at least three cleaned observations we use the ratio as a
    signal and apply only 45% of it, capped to -12% / +18% on the estimate.
    """
    if not recent_stats or not previous_stats:
        return {"available": False, "factor": ONE, "market_percent": 0, "applied_percent": 0}
    if int(recent_stats.get("count") or 0) < 3 or int(previous_stats.get("count") or 0) < 3:
        return {"available": False, "factor": ONE, "market_percent": 0, "applied_percent": 0}
    recent = Decimal(recent_stats.get("median") or 0)
    previous = Decimal(previous_stats.get("median") or 0)
    if recent <= 0 or previous <= 0:
        return {"available": False, "factor": ONE, "market_percent": 0, "applied_percent": 0}
    ratio = recent / previous
    # Ignore tiny movements; they are usually normal repair-price dispersion.
    raw_delta = ratio - ONE
    if abs(raw_delta) < Decimal("0.04"):
        return {"available": False, "factor": ONE, "market_percent": int((raw_delta * 100).quantize(Decimal("1"))), "applied_percent": 0}
    applied = raw_delta * Decimal("0.45")
    applied = max(Decimal("-0.12"), min(Decimal("0.18"), applied))
    factor = ONE + applied
    return {
        "available": True,
        "factor": factor,
        "market_percent": int((raw_delta * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
        "applied_percent": int((applied * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
        "recent_count": int(recent_stats.get("count") or 0),
        "previous_count": int(previous_stats.get("count") or 0),
    }


def smart_repair_price_estimate(*, brand=None, model=None, issue=None, part_quality=None, province=None, city=None,
                                minimum_sample=3, now=None, customer_type=None, require_model_issue=False):
    """Return a production-oriented repair price recommendation.

    Strategy:
    1. Prefer recent exact model+issue observations, with city/province only when
       enough local data exists.
    2. Clean extreme IQR outliers and use the median instead of the mean.
    3. For small exact samples, shrink the median toward a broader brand+issue
       prior so 1-2 unusual jobs cannot dominate the result.
    4. Return an uncertainty range and a numerical confidence score so the UI
       can explain how much the operator should trust the suggestion.
    """
    now = now or timezone.now()
    with public_schema_context():
        model_item = _catalog_item_for(model, "device_model")
        issue_item = _catalog_item_for(issue, "customer_issue")
        brand_item = _catalog_item_for(brand, "device_brand")
        if model_item and not brand_item:
            brand_item = model_item.parent
        model_ref = str(model_item.canonical_id) if model_item else model
        issue_ref = str(issue_item.canonical_id) if issue_item else issue
        brand_ref = str(brand_item.canonical_id) if brand_item else brand

        if not issue_ref:
            return {"available": False, "reason": "issue_required", "confidence": "low", "confidence_score": 0}

        candidates = []
        if model_ref:
            if require_model_issue:
                candidates.append(("model", None, None, None, "همین مدل و عیب ثبت‌شده"))
            elif city:
                candidates.append(("city", 365, province, city, "مدل و عیب مشابه در همین شهر"))
            if province and not require_model_issue:
                candidates.append(("province", 365, province, None, "مدل و عیب مشابه در همین استان"))
            if not require_model_issue:
                candidates.extend([
                ("model", 365, None, None, "مدل و عیب مشابه در ۱۲ ماه اخیر"),
                ("model", 730, None, None, "مدل و عیب مشابه در ۲۴ ماه اخیر"),
                ("model", None, None, None, "کل سوابق مدل و عیب مشابه"),
                ])

        chosen = None
        weakest = None
        for specificity, window_days, candidate_province, candidate_city, label in candidates:
            date_from = now - timedelta(days=window_days) if window_days else None
            stats = repair_price_statistics(
                model=model_ref,
                issue=issue_ref,
                part_quality=part_quality,
                province=candidate_province,
                city=candidate_city,
                date_from=date_from,
                minimum_sample=minimum_sample,
                customer_type=customer_type,
            )
            if stats.get("count"):
                weakest = (specificity, window_days, label, stats)
            if int(stats.get("count") or 0) >= minimum_sample:
                chosen = (specificity, window_days, label, stats)
                break
        if not chosen:
            chosen = weakest

        prior = None
        if brand_ref and not require_model_issue:
            prior_stats = repair_price_statistics(
                brand=brand_ref,
                issue=issue_ref,
                part_quality=part_quality,
                date_from=now - timedelta(days=730),
                minimum_sample=minimum_sample,
                customer_type=customer_type,
            )
            if prior_stats.get("count"):
                prior = ("brand", "برند و عیب مشابه", prior_stats)
        if not prior and not require_model_issue:
            prior_stats = repair_price_statistics(
                issue=issue_ref,
                part_quality=part_quality,
                date_from=now - timedelta(days=730),
                minimum_sample=minimum_sample,
                customer_type=customer_type,
            )
            if prior_stats.get("count"):
                prior = ("issue", "سوابق همین عیب در همه مدل‌ها", prior_stats)

        if not chosen and not prior:
            return {
                "available": False,
                "reason": "insufficient_history",
                "confidence": "low",
                "confidence_score": 0,
                "method": "robust_hierarchical_v2",
            }

        if chosen:
            specificity, window_days, source_label, stats = chosen
        else:
            specificity, source_label, stats = prior
            window_days = 730

        centre = Decimal(stats.get("median") or 0)
        prior_used = False
        prior_label = ""
        if chosen and prior and prior[2].get("median") and int(stats.get("count") or 0) < 10:
            # Empirical-Bayes style shrinkage: 2-3 exact repairs still matter,
            # but cannot completely override a much larger market history.
            exact_n = Decimal(int(stats.get("count") or 0))
            weight = exact_n / (exact_n + Decimal("4"))
            prior_centre = Decimal(prior[2]["median"])
            centre = (centre * weight) + (prior_centre * (ONE - weight))
            prior_used = True
            prior_label = prior[1]

        # Detect a sustained recent price trend for this exact model+issue.
        # This is intentionally model-level (not city-level) so a small local
        # market cannot create a false inflation signal.
        trend = {"available": False, "factor": ONE, "market_percent": 0, "applied_percent": 0}
        if model_ref:
            recent_stats = repair_price_statistics(
                model=model_ref, issue=issue_ref, part_quality=part_quality,
                date_from=now - timedelta(days=120), minimum_sample=3,
                customer_type=customer_type,
            )
            previous_stats = repair_price_statistics(
                model=model_ref, issue=issue_ref, part_quality=part_quality,
                date_from=now - timedelta(days=365), date_to=now - timedelta(days=120), minimum_sample=3,
                customer_type=customer_type,
            )
            trend = _trend_signal(recent_stats, previous_stats)
            if trend.get("available"):
                centre *= Decimal(trend["factor"])

        centre = centre.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        low = Decimal(stats.get("p20") or centre)
        high = Decimal(stats.get("p80") or centre)
        if trend.get("available"):
            low *= Decimal(trend["factor"])
            high *= Decimal(trend["factor"])
        if prior_used:
            prior_low = Decimal(prior[2].get("p20") or centre)
            prior_high = Decimal(prior[2].get("p80") or centre)
            low = min(low, prior_low)
            high = max(high, prior_high)
        if int(stats.get("count") or 0) < 5:
            # Sparse data gets a deliberately wider decision band.
            low = min(low, centre * Decimal("0.85"))
            high = max(high, centre * Decimal("1.15"))
        low = max(ZERO, low.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        high = max(low, high.quantize(Decimal("1"), rounding=ROUND_HALF_UP))

        score = _confidence_score(stats, window_days=window_days, specificity=specificity)
        if prior_used:
            score = min(100, score + 5)
        if trend.get("available") and abs(int(trend.get("market_percent") or 0)) >= 20:
            # A fast-moving market is useful information but intrinsically less certain.
            score = max(0, score - 4)
        return {
            "available": True,
            "suggested": centre,
            "min": low,
            "max": high,
            "median": stats.get("median"),
            "p20": stats.get("p20"),
            "p80": stats.get("p80"),
            "count": int(stats.get("count") or 0),
            "raw_count": int(stats.get("raw_count") or 0),
            "total_count": int(stats.get("total_count") or 0),
            "outliers_removed": int(stats.get("outliers_removed") or 0),
            "confidence_score": score,
            "confidence": _confidence_label(score),
            "source": source_label,
            "prior_used": prior_used,
            "prior_source": prior_label,
            "window_days": window_days,
            "trend_available": bool(trend.get("available")),
            "market_trend_percent": int(trend.get("market_percent") or 0),
            "trend_adjustment_percent": int(trend.get("applied_percent") or 0),
            "method": "robust_hierarchical_v2",
            "explanation": (
                ("میانه مقاوم + تعدیل سابقه گسترده‌تر برای نمونه کم" if prior_used else "میانه مقاوم پس از حذف داده پرت")
                + (f" + تعدیل کنترل‌شده روند بازار {int(trend.get('applied_percent') or 0):+d}٪" if trend.get("available") else "")
            ),
        }


def model_issue_price_statistics(model, *, recent_days=730, sample_limit_per_issue=400):
    """Price dashboard rows for one canonical device model in superadmin."""
    from saas.models import PlatformCatalogItem, PlatformRepairObservation

    with public_schema_context():
        if isinstance(model, PlatformCatalogItem):
            model_item = model
        else:
            model_item = _catalog_item_for(model, "device_model") or PlatformCatalogItem.objects.filter(
                item_type="device_model", pk=model
            ).first()
        if not model_item:
            return []
        qs = PlatformRepairObservation.objects.filter(
            is_eligible=True,
            canonical_model=model_item,
            canonical_issue__isnull=False,
            gross_price__gt=0,
        ).select_related("canonical_issue").order_by("-occurred_at", "-id")
        if recent_days:
            qs = qs.filter(occurred_at__gte=timezone.now() - timedelta(days=recent_days))

        now = timezone.now()
        recent_cutoff = now - timedelta(days=120)
        previous_cutoff = now - timedelta(days=365)
        grouped = defaultdict(lambda: {"values": [], "recent": [], "previous": [], "last_seen": None, "issue": None})
        # Bound the page work while retaining up to N recent observations per issue.
        for row in qs[:5000]:
            bucket = grouped[row.canonical_issue_id]
            if len(bucket["values"]) >= sample_limit_per_issue:
                continue
            bucket["issue"] = row.canonical_issue
            bucket["values"].append(row.gross_price)
            if row.occurred_at >= recent_cutoff:
                bucket["recent"].append(row.gross_price)
            elif row.occurred_at >= previous_cutoff:
                bucket["previous"].append(row.gross_price)
            if bucket["last_seen"] is None or row.occurred_at > bucket["last_seen"]:
                bucket["last_seen"] = row.occurred_at

        result = []
        for bucket in grouped.values():
            stats = _robust_stats(bucket["values"], minimum_sample=5)
            recent_stats = _robust_stats(bucket["recent"], minimum_sample=3)
            previous_stats = _robust_stats(bucket["previous"], minimum_sample=3)
            trend = _trend_signal(recent_stats, previous_stats)
            factor = Decimal(trend.get("factor") or ONE)
            suggested = Decimal(stats["median"] or 0) * factor
            low = Decimal(stats["p20"] or stats["min"] or suggested) * factor
            high = Decimal(stats["p80"] or stats["max"] or suggested) * factor
            score = _confidence_score(stats, window_days=recent_days, specificity="model")
            if trend.get("available") and abs(int(trend.get("market_percent") or 0)) >= 20:
                score = max(0, score - 4)
            result.append({
                "issue": bucket["issue"],
                "issue_name": bucket["issue"].name if bucket["issue"] else "عیب نامشخص",
                "count": stats["count"],
                "raw_count": stats["raw_count"],
                "outliers_removed": stats["outliers_removed"],
                "suggested": suggested.quantize(Decimal("1"), rounding=ROUND_HALF_UP),
                "min": low.quantize(Decimal("1"), rounding=ROUND_HALF_UP),
                "max": high.quantize(Decimal("1"), rounding=ROUND_HALF_UP),
                "confidence_score": score,
                "confidence": _confidence_label(score),
                "trend_available": bool(trend.get("available")),
                "market_trend_percent": int(trend.get("market_percent") or 0),
                "trend_adjustment_percent": int(trend.get("applied_percent") or 0),
                "last_seen": bucket["last_seen"],
            })
        result.sort(key=lambda row: (-row["count"], row["issue_name"]))
        return result
