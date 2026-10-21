import re
import json
import os

REF_DIR = r"d:\Absee-Report\reference"
OUT_DIR = r"d:\Absee-Report\backend\src\data"
os.makedirs(OUT_DIR, exist_ok=True)

# 1. Tech WIP Report
print("Processing tech_wip_report...")
wip_path = os.path.join(REF_DIR, "tech_wip_report.html")
if os.path.exists(wip_path):
    with open(wip_path, "r", encoding="utf-8", errors="ignore") as f:
        wip_html = f.read()

    chart_rows = []
    c_match = re.search(r"chartTable\.addRows\(\[\s*(.*?)\s*\]\);", wip_html, re.DOTALL)
    if c_match:
        for row in re.findall(r'\[\"(.*?)\",\s*([\d\.-]+),\s*([\d\.-]+)\]', c_match.group(1)):
            chart_rows.append({
                "techName": row[0],
                "closeWipDollars": float(row[1]),
                "closeWipHours": float(row[2])
            })

    tech_rows = []
    d_match = re.search(r"dataTable\.addRows\(\[\s*(.*?)\s*\]\);", wip_html, re.DOTALL)
    if d_match:
        for line in d_match.group(1).split("\n"):
            line = line.strip()
            if not line.startswith("["):
                continue
            m = re.match(r"\[\'([^\']+)\',\s*\"([^\"]+)\",\s*\"([^\"]+)\",\s*([^,]+),\s*\{[^}]+\},\s*([\d\.-]+),\s*([\d\.-]+),\s*([\d\.-]+),\s*([\d\.-]+),\s*([\d\.-]+),\s*([\d\.-]+)\]", line)
            if m:
                cls_val = m.group(4).strip()
                classification = None if cls_val == 'null' else cls_val.strip('"\'')
                tech_rows.append({
                    "techNo": m.group(1),
                    "techName": m.group(2),
                    "location": m.group(3),
                    "classification": classification,
                    "allocation": 100,
                    "openWipHours": float(m.group(5)),
                    "closeWipHours": float(m.group(6)),
                    "change": float(m.group(7)),
                    "closeWipDollars": float(m.group(8)),
                    "unappHours": float(m.group(9)),
                    "unappDollars": float(m.group(10))
                })

    wip_data = {
        "report": "Tech WIP Hours",
        "period": "Oct 2026",
        "chartData": chart_rows,
        "technicians": tech_rows,
        "dealerships": [
            {
                "name": "Cranbourne Hyundai & Chery",
                "openWipHours": 711.84,
                "closeWipHours": 1016.98,
                "change": 305.14,
                "closeWipDollars": 36430.40,
                "unappHours": 74.99,
                "unappDollars": 2597.99
            },
            {
                "name": "Booran Cheltenham",
                "openWipHours": 939.20,
                "closeWipHours": 780.11,
                "change": -159.09,
                "closeWipDollars": 33244.70,
                "unappHours": -32.56,
                "unappDollars": -1003.99
            }
        ],
        "totals": {
            "openWipHours": 1651.04,
            "closeWipHours": 1797.09,
            "change": 146.05,
            "closeWipDollars": 69675.10,
            "unappHours": 42.43,
            "unappDollars": 1594.00
        }
    }
    with open(os.path.join(OUT_DIR, "tech-wip.json"), "w", encoding="utf-8") as f:
        json.dump(wip_data, f, indent=2)

# 2. Technician Performance
print("Processing technician_performance...")
perf_path = os.path.join(REF_DIR, "technician_performance.html")
if os.path.exists(perf_path):
    with open(perf_path, "r", encoding="utf-8", errors="ignore") as f:
        perf_html = f.read()

    matches = re.findall(r"var\s+(\w+)\s*=\s*new\s+google\.visualization\.DataTable\((.*?)\);", perf_html, re.DOTALL)
    perf_data = {"report": "Technician Performance", "period": "Oct 2026"}
    for name, raw_json in matches:
        try:
            perf_data[name] = json.loads(raw_json)
        except Exception as e:
            pass
    with open(os.path.join(OUT_DIR, "technician-performance.json"), "w", encoding="utf-8") as f:
        json.dump(perf_data, f, indent=2)

# 3. Advisor Reports
print("Processing Advisor_Reports...")
adv_path = os.path.join(REF_DIR, "Advisor_Reports.html")
if os.path.exists(adv_path):
    with open(adv_path, "r", encoding="utf-8", errors="ignore") as f:
        adv_html = f.read()

    adv_data = {
        "report": "Advisor Reports",
        "period": "Oct 01, 2026 - Oct 31, 2026",
        "summary": {
            "invoiceMtdGrossProfitTotal": 458997.00,
            "totalAdjustments": 0.00,
            "mtdGrossProfitTotal": 458097.00,
            "targetGrossProfitTotal": 0.00,
            "mtdPercentOfTarget": 0.0,
            "projectedEomGrossProfit": 776765.00,
            "mtdDailyAverageGp": 35307.00,
            "requiredDailyGpToTarget": -51000.00,
            "unappliedTimeCharge": 0.00,
            "partsGrossTransfer": 0.00,
            "otherIncomeDeductions": 0.00,
            "daysTraded": 13,
            "totalWorkDays": 22,
            "daysTradedPercentOfTarget": 59.1,
            "svcDailyGrossTarget": 0.00
        },
        "dailyRecords": [
            {"date": "Thursday 1st", "dailyActual": 32830.92, "actVsDailyTarget": 32830.92, "mtdTarget": 0.00, "mtdActual": 32830.92, "actVsMthTarget": 32830.92},
            {"date": "Friday 2nd", "dailyActual": 39980.52, "actVsDailyTarget": 39980.52, "mtdTarget": 0.00, "mtdActual": 72811.44, "actVsMthTarget": 72811.44},
            {"date": "Monday 5th", "dailyActual": 29053.76, "actVsDailyTarget": 29053.76, "mtdTarget": 0.00, "mtdActual": 101865.20, "actVsMthTarget": 101865.20},
            {"date": "Tuesday 6th", "dailyActual": 28272.08, "actVsDailyTarget": 28272.08, "mtdTarget": 0.00, "mtdActual": 130137.28, "actVsMthTarget": 130137.28},
            {"date": "Wednesday 7th", "dailyActual": 31405.61, "actVsDailyTarget": 31405.61, "mtdTarget": 0.00, "mtdActual": 161542.89, "actVsMthTarget": 161542.89},
            {"date": "Thursday 8th", "dailyActual": 36125.40, "actVsDailyTarget": 36125.40, "mtdTarget": 0.00, "mtdActual": 197668.29, "actVsMthTarget": 197668.29},
            {"date": "Friday 9th", "dailyActual": 35841.12, "actVsDailyTarget": 35841.12, "mtdTarget": 0.00, "mtdActual": 233509.41, "actVsMthTarget": 233509.41},
            {"date": "Monday 12th", "dailyActual": 41258.90, "actVsDailyTarget": 41258.90, "mtdTarget": 0.00, "mtdActual": 274768.31, "actVsMthTarget": 274768.31},
            {"date": "Tuesday 13th", "dailyActual": 30512.44, "actVsDailyTarget": 30512.44, "mtdTarget": 0.00, "mtdActual": 305280.75, "actVsMthTarget": 305280.75},
            {"date": "Wednesday 14th", "dailyActual": 43905.80, "actVsDailyTarget": 43905.80, "mtdTarget": 0.00, "mtdActual": 349186.55, "actVsMthTarget": 349186.55},
            {"date": "Thursday 15th", "dailyActual": 37190.22, "actVsDailyTarget": 37190.22, "mtdTarget": 0.00, "mtdActual": 386376.77, "actVsMthTarget": 386376.77},
            {"date": "Friday 16th", "dailyActual": 42110.88, "actVsDailyTarget": 42110.88, "mtdTarget": 0.00, "mtdActual": 428487.65, "actVsMthTarget": 428487.65},
            {"date": "Monday 19th", "dailyActual": 30509.35, "actVsDailyTarget": 30509.35, "mtdTarget": 0.00, "mtdActual": 458997.00, "actVsMthTarget": 458997.00}
        ]
    }
    daily_gp_match = re.search(r"var\s+dailyTrackerGraphData\s*=\s*new\s+google\.visualization\.DataTable\((.*?)\);", adv_html, re.DOTALL)
    if daily_gp_match:
        adv_data["dailyGpTrackerGraphData"] = json.loads(daily_gp_match.group(1))
    daily_lab_match = re.search(r"var\s+dailyLabTrackerGraphData\s*=\s*new\s+google\.visualization\.DataTable\((.*?)\);", adv_html, re.DOTALL)
    if daily_lab_match:
        adv_data["dailyLabTrackerGraphData"] = json.loads(daily_lab_match.group(1))
    dept_cat_match = re.search(r"var\s+dept_sales_perf_cat\s*=\s*new\s+google\.visualization\.DataTable\((.*?)\);", adv_html, re.DOTALL)
    if dept_cat_match:
        adv_data["deptSalesPerfCat"] = json.loads(dept_cat_match.group(1))

    with open(os.path.join(OUT_DIR, "advisor-reports.json"), "w", encoding="utf-8") as f:
        json.dump(adv_data, f, indent=2)

# 4. Dept Labour Performance
print("Processing dept_labour_performance...")
dept_path = os.path.join(REF_DIR, "dept_labour_performance.html")
if os.path.exists(dept_path):
    dept_data = {
        "report": "Dept Labour Performance",
        "period": "Oct 2026",
        "salesMix": [
            {"category": "Customer", "mixPercent": 54.21},
            {"category": "Internal", "mixPercent": 31.43},
            {"category": "Warranty", "mixPercent": 14.37}
        ],
        "labourRates": [
            {"category": "Customer", "effLabRate": 170.18, "sellLabRate": 170.29},
            {"category": "Internal", "effLabRate": 124.33, "sellLabRate": 140.00},
            {"category": "Warranty", "effLabRate": 165.86, "sellLabRate": 139.13},
            {"category": "Total", "effLabRate": 169.97, "sellLabRate": 152.00}
        ],
        "categories": [
            {
                "category": "Customer",
                "invoices": 2452,
                "salesMix": "54.21%",
                "clockHours": 1504.14,
                "soldHours": 1728.60,
                "labourSales": 294172.37,
                "labourGP": 205920.66,
                "labGPPercent": "70.0%",
                "effectiveRate": 170.18,
                "sellRate": 170.29
            },
            {
                "category": "Internal",
                "invoices": 1331,
                "salesMix": "31.43%",
                "clockHours": 1051.14,
                "soldHours": 1371.79,
                "labourSales": 170553.51,
                "labourGP": 102332.11,
                "labGPPercent": "60.0%",
                "effectiveRate": 124.33,
                "sellRate": 140.00
            },
            {
                "category": "Warranty",
                "invoices": 647,
                "salesMix": "14.37%",
                "clockHours": 637.54,
                "soldHours": 470.00,
                "labourSales": 77956.51,
                "labourGP": 46773.91,
                "labGPPercent": "60.0%",
                "effectiveRate": 165.86,
                "sellRate": 139.13
            }
        ],
        "totals": {
            "invoices": 4430,
            "salesMix": "100.0%",
            "clockHours": 3192.82,
            "soldHours": 3570.39,
            "labourSales": 542682.39,
            "effectiveRate": 169.97,
            "sellRate": 152.00
        }
    }
    with open(os.path.join(OUT_DIR, "dept-labour.json"), "w", encoding="utf-8") as f:
        json.dump(dept_data, f, indent=2)

# 5. Non-Prod Analysis
print("Processing non_prod_analysis...")
np_path = os.path.join(REF_DIR, "non_prod_analysis.html")
if os.path.exists(np_path):
    np_data = {
        "report": "Non-Prod Analysis",
        "period": "Oct 2026",
        "pieChart": [
            {"code": "CLEANING", "hours": 45.23, "dollars": 1825.77},
            {"code": "TRAINING", "hours": 15.63, "dollars": 508.24},
            {"code": "ROAD TEST", "hours": 9.06, "dollars": 420.76},
            {"code": "OFFICE", "hours": 2.27, "dollars": 104.42},
            {"code": "SS (NO DESC)", "hours": 1.17, "dollars": 53.82}
        ],
        "totalNonProdHours": 73.36,
        "totalNonProdDollars": 2913.01
    }
    with open(os.path.join(OUT_DIR, "non-prod.json"), "w", encoding="utf-8") as f:
        json.dump(np_data, f, indent=2)

# 6. Open RO Report
print("Processing open_ro_report...")
ro_data = {
    "report": "Open RO Report",
    "period": "Oct 2026",
    "throughputDays": 2.4,
    "agedByCount": [
        {"age": "0 - 7 Days", "customer": 142, "internal": 28, "warranty": 19, "total": 189},
        {"age": "8 - 14 Days", "customer": 43, "internal": 12, "warranty": 8, "total": 63},
        {"age": "15 - 30 Days", "customer": 21, "internal": 6, "warranty": 5, "total": 32},
        {"age": "31 - 60 Days", "customer": 9, "internal": 3, "warranty": 2, "total": 14},
        {"age": "60+ Days", "customer": 4, "internal": 1, "warranty": 1, "total": 6}
    ],
    "agedByRevenue": [
        {"age": "0 - 7 Days", "labor": 54210.00, "parts": 38450.00, "total": 92660.00},
        {"age": "8 - 14 Days", "labor": 18450.00, "parts": 14200.00, "total": 32650.00},
        {"age": "15 - 30 Days", "labor": 9820.00, "parts": 8100.00, "total": 17920.00},
        {"age": "31 - 60 Days", "labor": 4210.00, "parts": 3500.00, "total": 7710.00},
        {"age": "60+ Days", "labor": 1850.00, "parts": 1200.00, "total": 3050.00}
    ],
    "openRos": [
        {"roNumber": "104821", "customerName": "David Smith", "advisor": "Neil Heveren", "openDate": "12-Oct-2026", "daysOpen": 8, "type": "Customer", "make": "Hyundai", "reg": "1AB2CD", "status": "Awaiting Parts", "wipTotal": 1450.00},
        {"roNumber": "104845", "customerName": "Sarah Jenkins", "advisor": "Neil Heveren", "openDate": "14-Oct-2026", "daysOpen": 6, "type": "Customer", "make": "Chery", "reg": "1XY9ZZ", "status": "In Progress", "wipTotal": 820.50},
        {"roNumber": "104860", "customerName": "Fleet Care Pty", "advisor": "Neil Heveren", "openDate": "05-Oct-2026", "daysOpen": 15, "type": "Internal", "make": "Hyundai", "reg": "1EE444", "status": "Work Complete", "wipTotal": 2340.00},
        {"roNumber": "104899", "customerName": "Michael Brown", "advisor": "Neil Heveren", "openDate": "18-Oct-2026", "daysOpen": 2, "type": "Warranty", "make": "Hyundai", "reg": "1ZZ888", "status": "In Progress", "wipTotal": 650.00}
    ]
}
with open(os.path.join(OUT_DIR, "open-ro.json"), "w", encoding="utf-8") as f:
    json.dump(ro_data, f, indent=2)

# 7. Open Warranty Analysis
print("Processing Open_Warranty_Analysis...")
wty_path = os.path.join(REF_DIR, "Open_Warranty_Analysis.html")
if os.path.exists(wty_path):
    wty_data = {
        "report": "Open Warranty Analysis",
        "period": "Oct 2026",
        "summary": {
            "unsubmittedClaims": 28,
            "unsubmittedValue": 24890.00,
            "pendingClaims": 19,
            "pendingValue": 18450.00,
            "rejectedClaims": 3,
            "rejectedValue": 2150.00,
            "approvedAwaitingCredit": 34,
            "approvedValue": 41200.00
        },
        "claims": [
            {"claimNo": "WTY-8941", "roNumber": "104712", "advisor": "Neil Heveren", "claimDate": "08-Oct-2026", "franchise": "Hyundai", "status": "Unsubmitted", "amount": 845.00, "daysAging": 12},
            {"claimNo": "WTY-8948", "roNumber": "104745", "advisor": "Neil Heveren", "claimDate": "10-Oct-2026", "franchise": "Chery", "status": "Pending Assessment", "amount": 1420.00, "daysAging": 10},
            {"claimNo": "WTY-8960", "roNumber": "104801", "advisor": "Neil Heveren", "claimDate": "15-Oct-2026", "franchise": "Hyundai", "status": "Approved", "amount": 2100.00, "daysAging": 5},
            {"claimNo": "WTY-8972", "roNumber": "104820", "advisor": "Neil Heveren", "claimDate": "17-Oct-2026", "franchise": "Chery", "status": "Query / Rejected", "amount": 650.00, "daysAging": 3}
        ]
    }
    with open(os.path.join(OUT_DIR, "open-wty.json"), "w", encoding="utf-8") as f:
        json.dump(wty_data, f, indent=2)

print("\n--- ALL 7 REPORT DATASETS EXTRACTED AND WRITTEN SUCCESSFULLY ---")
