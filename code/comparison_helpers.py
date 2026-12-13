
def build_comparisons(data, case_deliveries, ads, cutoff, event,
                      metric_name, operator, secondary_limit):

    delivery_map = {
        d["delivery_id"]: d for d in case_deliveries
    }

    arm_rows = [
        x for x in data["ab_tests"]
        if x["delivery_id"] in delivery_map
        and x["reported_on"]
        and x["reported_on"] <= cutoff
    ]

    groups = {}
    for row in arm_rows:
        groups.setdefault(row["comparison_id"], []).append(row)

    comparisons = []
    evidence = []

    for comparison_id, arms in groups.items():
        if len(arms) < 2:
            continue

        arm_names = []
        varied = []
        held_fixed = []
        results = []

        for arm in arms:
            delivery_id = arm["delivery_id"]
            delivery = delivery_map[delivery_id]
            ad = ads.get(delivery["ad_id"], {})

            arm_names.append(arm["arm_id"])

            changed = arm.get("changed_element")
            if changed and changed not in varied:
                varied.append(changed)

            fixed = arm.get("held_fixed")
            if fixed and fixed not in held_fixed:
                held_fixed.append(fixed)

            cta = ad.get("cta")
            if cta:
                varied.append("CTA: " + str(cta))

            reports = [
                x for x in data["outcome_reports"]
                if x["delivery_id"] == delivery_id
                and x["event"] == event
                and x["stage"] == "outcome"
                and x["reported_on"]
                and x["reported_on"] <= cutoff
                and x["count"] is not None
            ]

            reports.sort(key=lambda x: x["reported_on"], reverse=True)

            if not reports:
                results.append({
                    "arm": arm["arm_id"],
                    "outcome": None,
                    "cost_per_outcome": None,
                    "secondary_rate_pct": None
                })
                continue

            primary = reports[0]
            count = float(primary["count"])
            spend = float(delivery["spend_usd"])

            secondary_reports = [
                x for x in data["secondary_reports"]
                if x["delivery_id"] == delivery_id
                and x["metric"] == metric_name
                and x["reported_on"]
                and x["reported_on"] <= cutoff
                and x["numerator"] is not None
                and x["denominator"] is not None
                and float(x["denominator"]) > 0
            ]

            secondary_reports.sort(
                key=lambda x: x["reported_on"], reverse=True
            )

            rate = None
            passed = None

            if secondary_reports:
                sr = secondary_reports[0]
                rate = (
                    float(sr["numerator"])
                    / float(sr["denominator"]) * 100
                )

                if operator in ("<=", "≤"):
                    passed = rate <= secondary_limit
                elif operator in (">=", "≥"):
                    passed = rate >= secondary_limit

            results.append({
                "arm": arm["arm_id"],
                "outcome": int(count),
                "cost_per_outcome": (
                    round(spend / count, 2) if count > 0 else None
                ),
                "secondary_rate_pct": (
                    round(rate, 2) if rate is not None else None
                ),
                "secondary_pass": passed
            })

            evidence.append({
                "source_id": primary["report_id"],
                "detail": "A/B arm's latest qualifying outcome report"
            })

            if secondary_reports:
                evidence.append({
                    "source_id": secondary_reports[0]["report_id"],
                    "detail": "A/B arm's latest secondary metric report"
                })

        if len(results) < 2:
            continue

        finding_parts = []

        for result in results:
            if result["outcome"] is None:
                finding_parts.append(
                    result["arm"] + ": qualifying outcome pending"
                )
            else:
                finding_parts.append(
                    result["arm"] + ": "
                    + str(result["outcome"]) + " outcomes, $"
                    + str(result["cost_per_outcome"])
                    + " per outcome; secondary rate "
                    + str(result["secondary_rate_pct"])
                    + "% (" 
                    + ("passes" if result["secondary_pass"] else
                       "fails or is not confirmed")
                    + " limit)"
                )

        comparisons.append({
            "status": "analyzed",
            "comparison_id": comparison_id,
            "arms": arm_names,
            "varied": list(dict.fromkeys(varied)),
            "held_fixed": held_fixed,
            "finding": ". ".join(finding_parts)
        })

        evidence.append({
            "source_id": comparison_id,
            "detail": "Reported randomized A/B experiment"
        })

    return comparisons, evidence
