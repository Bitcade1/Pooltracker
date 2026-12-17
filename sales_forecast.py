"""Read-only projections from the Orders tab used by the invoice importer."""

from collections import Counter
from datetime import date, timedelta
import re

from invoice_sheet_sync import source_order_date


def project_units(counts, days, horizon):
    """Round once overall, then give spare units to the largest remainders."""
    projected = [count * horizon // days for count in counts]
    target = (sum(counts) * horizon + days // 2) // days
    ranked = sorted(range(len(counts)), key=lambda i: counts[i] * horizon % days, reverse=True)
    for index in ranked[:target - sum(projected)]:
        projected[index] += 1
    return projected


def sheet_catalogue(source):
    # The invoice catalogue also retains PO-only and retired products.
    # Each sheet column includes a key even for zero-volume SKUs.
    skus = {sku for order in source["invoices"] for sku in order["quantities"]}
    return [p for p in source["products"] if not skus or p["sku"] in skus]


def sales_forecast(source, today, history_days, horizon, manual=None):
    orders = sorted(
        [(date.fromisoformat(source_order_date(order, source)[0]), order)
         for order in source["invoices"]],
        key=lambda pair: pair[0],
    )
    start = today - timedelta(days=history_days)
    end = today + timedelta(days=horizon)
    if orders and orders[0][0] < today:
        start = max(start, orders[0][0])
    days = history_days if manual is not None else (today - start).days
    history, scheduled = Counter(), Counter()
    months = {}
    notices = [warning["message"] for warning in source.get("sync_warnings", [])]
    for delivery, order in orders:
        quantities = order["quantities"]
        total = sum(quantities.values())
        if start <= delivery < today:
            history.update(quantities)
        elif today <= delivery < end:
            scheduled.update(quantities)
        month = months.setdefault(delivery.replace(day=1), {
            "past": 0, "future": 0, "deliveries": [],
        })
        month["past" if delivery < today else "future"] += total
        month["deliveries"].append({"date": delivery, "total": total})
        if total != order["expected_quantity"]:
            notices.append(
                f"{delivery:%d %b %Y} has {total} tables across product rows. "
                f"The heading says {order['expected_quantity']}. This page uses {total}."
            )

    if manual is not None:
        history = Counter(manual)
    products = sheet_catalogue(source)
    counts = [history[p["sku"]] for p in products]
    projections = project_units(counts, days, horizon)
    rows = []
    sizes = Counter()
    for product, count, projection in zip(products, counts, projections):
        name = product["description"].removeprefix("Signature ")
        size = re.search(r"\b([67])\s*ft\b", name, re.I)
        sizes[size[1] + "ft" if size else "Other"] += projection
        rows.append(dict(sku=product["sku"], name=name, count=count, projected=projection,
                         booked=scheduled[product["sku"]]))
    if manual is None:
        rows.sort(key=lambda row: -row["projected"])
    return dict(
        rows=rows, sizes=sizes, months=months, notices=notices,
        last_delivery=orders[-1][0] if orders else None,
        peak=max([1] + [m["past"] + m["future"] for m in months.values()]),
        start=start, today=today, yesterday=today - timedelta(days=1), end=end - timedelta(days=1),
        days=days, history_days=history_days, horizon=horizon,
        total=sum(counts), projected=sum(projections), booked=sum(scheduled.values()),
        manual=manual is not None, has_history=bool(history) or manual is not None,
    )
