import csv
from collections import Counter, defaultdict

with open("dataset/marketing_requests.csv", newline="", encoding="utf-8") as f:
    requests = list(csv.DictReader(f))

print("TOTAL REQUESTS:", len(requests))

for field in ["objective", "success_event", "secondary_metric", "campaign_id"]:
    print("\n==========", field.upper(), "==========")
    counts = Counter(r[field] for r in requests)
    for name, count in counts.most_common():
        print(name, ":", count)

print("\n========== EXAMPLE REQUEST PER OBJECTIVE ==========")

groups = defaultdict(list)

for r in requests:
    groups[r["objective"]].append(r)

for objective, cases in sorted(groups.items()):
    r = cases[0]
    print("\nOBJECTIVE:", objective)
    print("CASE:", r["case_id"])
    print("CAMPAIGN:", r["campaign_id"])
    print("QUESTION:", r["question"])
    print("SUCCESS EVENT:", r["success_event"])
    print("SECONDARY:", r["secondary_metric"])
    print("LIMIT:", r["secondary_operator"], r["secondary_limit_pct"])
    print("BUDGET:", r["budget_usd"])
    print("AS OF:", r["as_of"])
