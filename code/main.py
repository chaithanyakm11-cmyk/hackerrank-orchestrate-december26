
import csv
import json
import re
from datetime import date
from data_loader import load_all_data
from comparison_helpers import build_comparisons
OUTPUT_FILE = "output.csv"

def before_cutoff(row, cutoff):
    return bool(row.get("reported_on")) and row["reported_on"] <= cutoff

def latest_by_delivery(rows, cutoff):
    result = {}
    for row in rows:
        if before_cutoff(row, cutoff):
            key = row["delivery_id"]
            if key not in result or row["reported_on"] > result[key]["reported_on"]:
                result[key] = row
    return result

def signed_values(question):
    # Extract signed contribution amounts such as "$22 per qualifying unit for ad_09"
    return {
        ad: float(value)
        for value, ad in re.findall(
            r"\$(\d+(?:\.\d+)?)\s+per qualifying unit for (ad_\d+)",
            question,
            re.I
        )
    }

def main():
    requests, data = load_all_data()

    ads = {x["ad_id"]: x for x in data["ads"]}
    scopes = data["case_scopes"]
    deliveries = data["delivery_report"]
    outcomes = data["outcome_reports"]
    secondary = data["secondary_reports"]
    limits = data["ad_limits"]

    fields = [
        "case_id", "allocations_json", "unallocated_budget_usd",
        "decision_metrics_json", "creative_recommendations_json",
        "comparisons_json", "evidence_refs_json", "rationale"
    ]

    with open(OUTPUT_FILE, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()

        for req in requests:
            case_id = req["case_id"]
            cutoff = req["as_of"]
            budget = float(req["budget_usd"])
            objective = req["objective"]
            event = req["success_event"]
            metric_name = req["secondary_metric"]
            operator = req["secondary_operator"]
            secondary_limit = float(req["secondary_limit_pct"])

            eligible_scopes = {
                s["scope_id"]: s for s in scopes
                if s["case_id"] == case_id and int(s["eligible"]) == 1
            }

            case_deliveries = [
                d for d in deliveries
                if d["scope_id"] in eligible_scopes
                and d["delivery_date"] <= cutoff
            ]

            # Keep the latest confirmed report for each delivery.
            primary_reports = latest_by_delivery(
                [o for o in outcomes
                 if o["event"] == event and o["stage"] == "outcome"],
                cutoff
            )
            secondary_reports = latest_by_delivery(
                [s for s in secondary if s["metric"] == metric_name],
                cutoff
            )

            candidates = []
            evidence = []
            
            for delivery in case_deliveries:
                ad_id = delivery["ad_id"]
                scope_id = delivery["scope_id"]
                scope = eligible_scopes[scope_id]

                ad = ads.get(ad_id)
                primary = primary_reports.get(delivery["delivery_id"])
                second = secondary_reports.get(delivery["delivery_id"])

                if not ad or not primary:
                    continue

                # A report must belong to the same delivery.
                if primary["count"] is None:
                  continue
                count = float(primary["count"])
                spend = float(delivery["spend_usd"])
                if count <= 0:
                    continue

                secondary_value = None
                secondary_pass = False

                if (
                    second
                    and second["numerator"] is not None
                    and second["denominator"] is not None
                    and float(second["denominator"]) > 0
                ):
                    secondary_value = (
                        float(second["numerator"])
                        / float(second["denominator"]) * 100
                    )
                    if operator in ("<=", "≤"):
                        secondary_pass = secondary_value <= secondary_limit
                    elif operator in (">=", "≥"):
                        secondary_pass = secondary_value >= secondary_limit

                # Use only limits published and effective by the cutoff.
                valid_limits = [                    x for x in limits
                    if x["scope_id"] == scope_id
                    and x["ad_id"] == ad_id
                    and x["effective_on"] <= cutoff
                    and before_cutoff(x, cutoff)
                ]
                valid_limits.sort(
                    key=lambda x: (x["effective_on"], x["reported_on"]),
                    reverse=True
                )

                ad_cap = (
                    float(valid_limits[0]["max_spend_usd"])
                    if valid_limits else float("inf")
                )
                scope_cap = float(scope["max_spend_usd"]) if scope["max_spend_usd"] not in (None, "") else float("inf")
                cap = min(ad_cap, scope_cap)

                if cap <= 0:
                    continue

                candidates.append({
                    "ad_id": ad_id,
                    "scope_id": scope_id,
                    "delivery_id": delivery["delivery_id"],
                    "count": count,
                    "spend": spend,
                    "secondary": secondary_value,
                    "secondary_pass": secondary_pass,
                    "cap": cap,
                    "primary_report": primary,
                    "secondary_report": second,
                    "limit": valid_limits[0] if valid_limits else None
                })

            allocations = []
            metrics = []
            comparisons, comparison_evidence = build_comparisons(
                data, case_deliveries, ads, cutoff, event,
                metric_name, operator, secondary_limit
            )
            evidence.extend(comparison_evidence)
            remaining = budget
            values = signed_values(req["question"])

            # Only candidates with a confirmed passing secondary metric qualify.
            qualified = [c for c in candidates if c["secondary_pass"]]

            if objective == "cost_per_outcome":
                # Lower historical cost per confirmed outcome is better.
                qualified = [c for c in qualified if c["count"] > 0]
                qualified.sort(key=lambda c: c["spend"] / c["count"])

                used_scopes = set()
                for c in qualified:
                    if remaining <= 0 or c["scope_id"] in used_scopes:
                        continue
                    amount = min(remaining, c["cap"])
                    if amount <= 0:
                        continue
                    allocations.append({
                        "ad_variant_id": c["ad_id"],
                        "scope": {"scope_id": c["scope_id"]},
                        "allocation_usd": round(amount, 2)
                    })
                    remaining -= amount
                    used_scopes.add(c["scope_id"])

            elif objective == "net_value":
                # Prefer the highest historical contribution per dollar spent.
                for c in qualified:
                    unit_value = values.get(c["ad_id"])
                    if unit_value is None:
                        unit_value = float(req.get("outcome_value_usd") or 0)
                    c["score"] = (c["count"] * unit_value) / c["spend"]

                qualified = [c for c in qualified if c.get("score", 0) > 0]
                qualified.sort(key=lambda c: c["score"], reverse=True)

                if qualified:
                    c = qualified[0]
                    amount = min(remaining, c["cap"])
                    if amount > 0:
                        allocations.append({
                            "ad_variant_id": c["ad_id"],
                            "scope": {"scope_id": c["scope_id"]},
                            "allocation_usd": round(amount, 2)
                        })
                        remaining -= amount

            elif objective == "max_confirmed_outcomes":
                # Signed indivisible blocks: never allocate a partial block.
                blocks = []
                for c in qualified:
                    if c["limit"] is None:
                        continue
                    amount = float(c["limit"]["max_spend_usd"])
                    if amount <= remaining and amount <= c["cap"]:
                        projected = int(amount / c["spend"] * c["count"])
                        blocks.append((projected, c, amount))

                blocks.sort(key=lambda x: x[0], reverse=True)
                if blocks:
                    projected, c, amount = blocks[0]
                    allocations.append({
                        "ad_variant_id": c["ad_id"],
                        "scope": {"scope_id": c["scope_id"]},
                        "allocation_usd": round(amount, 2)
                    })
                    remaining -= amount

            for c in candidates:
                primary_value = c["count"] / c["spend"]
                metrics.append({
                    "ad_variant_id": c["ad_id"],
                    "scope": {"scope_id": c["scope_id"]},
                    "primary": {
                        "name": event,
                        "value": round(primary_value, 4),
                        "unit": "confirmed_outcomes_per_usd"
                    },
                    "secondary": {
                        "name": metric_name,
                        "value": (
                            round(c["secondary"], 4)
                            if c["secondary"] is not None else None
                        ),
                        "unit": "percent",
                        "status": (
                            "pass" if c["secondary_pass"]
                            else "pending_or_fail"
                        ),
                        "operator": operator,
                        "limit": secondary_limit,
                        "meets_limit": c["secondary_pass"]
                    }
                })

                evidence.append({
                    "source_id": c["primary_report"]["report_id"],
                    "detail": "Confirmed primary outcome report for this delivery"
                })
                if c["secondary_report"]:
                    evidence.append({
                        "source_id": c["secondary_report"]["report_id"],
                        "detail": "Secondary metric report for this delivery"
                    })
                if c["limit"]:
                    evidence.append({
                        "source_id": c["limit"]["limit_id"],
                        "detail": "Ad-specific spending limit"
                    })
                evidence.append({
                    "source_id": c["delivery_id"],
                    "detail": "Historical delivery and spend data"
                })

            rationale = (
                "Selected eligible ads using evidence available by "
                + cutoff
                + ". Confirmed outcomes and the secondary metric were checked. "
                + "Unallocated budget: $"
                + str(round(remaining, 2))
                + "."
            )

            writer.writerow({
                "case_id": case_id,
                "allocations_json": json.dumps(allocations),
                "unallocated_budget_usd": round(remaining, 2),
                "decision_metrics_json": json.dumps(metrics),
                "creative_recommendations_json": "[]",
                "comparisons_json": json.dumps(comparisons),
                "evidence_refs_json": json.dumps(evidence),
                "rationale": rationale
            })

    print("Requests processed:", len(requests))
    print("Output generated:", OUTPUT_FILE)

if __name__ == "__main__":
    main()

