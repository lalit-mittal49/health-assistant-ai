"""Reproducible evaluation suite measuring latency, extraction accuracy, RAG retrieval,
schema compliance, urgent-case detection, price match quality, and memory usage.

Run from backend/:
    .venv\\Scripts\\python scripts\\run_benchmarks.py
"""
import json
import os
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="hc-bench-")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_tmp, 'bench.db').as_posix()}"
os.environ["LLM_PROVIDER"] = "offline"
os.environ["LIVE_PRICES"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fitz
from fastapi.testclient import TestClient

from app import emergency, labs, pricing, rag, triage
from app.agents import run_analysis
from app.main import app
from app.schemas import DiagnosticReportSchema


def p95(values: list[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, int(0.95 * (len(s) - 1)))
    return s[idx]


def bench_latency(client: TestClient) -> dict:
    # Register + profile
    r = client.post("/api/auth/register", json={"email": "bench@test.com", "password": "password123"})
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    profile = {
        "name": "Benchmark Patient", "age": 30, "sex": "male", "allergies": ["penicillin"],
        "medications": [], "diet_preference": "veg", "region": "north",
        "emergency_contact_name": "Contact", "emergency_contact_phone": "9876543210",
    }
    client.put("/api/profile", json=profile, headers=h)

    t_health, t_start, t_analyze, t_pdf = [], [], [], []
    for i in range(10):
        t0 = time.perf_counter()
        client.get("/api/health")
        t_health.append((time.perf_counter() - t0) * 1000)

        t0 = time.perf_counter()
        c = client.post("/api/cases", json={
            "complaint": f"Fever for 3 days with headache and joint pain ({i})",
            "duration": "3 days", "severity": 6,
        }, headers=h).json()
        t_start.append((time.perf_counter() - t0) * 1000)

        cid = c["id"]
        t0 = time.perf_counter()
        client.post(f"/api/cases/{cid}/analyze", headers=h)
        t_analyze.append((time.perf_counter() - t0) * 1000)

        t0 = time.perf_counter()
        client.get(f"/api/cases/{cid}/report.pdf", headers=h)
        t_pdf.append((time.perf_counter() - t0) * 1000)

    all_api = t_start + t_analyze + t_pdf
    return {
        "health_median_ms": round(statistics.median(t_health), 2),
        "case_start_median_ms": round(statistics.median(t_start), 2),
        "analyze_median_ms": round(statistics.median(t_analyze), 2),
        "analyze_p95_ms": round(p95(t_analyze), 2),
        "pdf_median_ms": round(statistics.median(t_pdf), 2),
        "overall_median_ms": round(statistics.median(all_api), 2),
        "overall_p95_ms": round(p95(all_api), 2),
        "samples": len(all_api),
    }


def bench_lab_extraction() -> dict:
    samples = [
        {
            "sex": "male",
            "text": "\n".join([
                "Haemoglobin 14.1 g/dL 13.0 - 17.0",
                "Total Leucocyte Count 3100 /cumm 4000 - 11000",
                "Platelet Count 92000 /cumm 150000 - 410000",
                "PCV 46 % 40 - 50",
            ]),
            "expected": {
                "hemoglobin": (14.1, "normal"),
                "wbc": (3100.0, "low"),
                "platelets": (92000.0, "low"),
                "pcv": (46.0, "normal"),
            },
        },
        {
            "sex": "female",
            "text": "\n".join([
                "Haemoglobin 9.8 g/dL 12.0 - 15.0",
                "TSH (3rd generation) 8.4 mIU/L 0.4 - 4.5",
                "HbA1c 7.2 % 4.0 - 5.6",
                "Vitamin D (25-OH) 16.5 ng/mL 30 - 100",
                "SGOT 64 U/L 0 - 40",
            ]),
            "expected": {
                "hemoglobin": (9.8, "low"),
                "tsh": (8.4, "high"),
                "hba1c": (7.2, "high"),
                "vitamin_d": (16.5, "low"),
                "sgot": (64.0, "high"),
            },
        },
        {
            "sex": "male",
            "text": "\n".join([
                "Platelets 18 x10^3/uL",
                "Serum Creatinine 1.0 mg/dL 0.7 - 1.3",
                "Fasting Blood Sugar 108 mg/dL 70 - 100",
            ]),
            "expected": {
                "platelets": (18.0, "critical_low"),
                "creatinine": (1.0, "normal"),
                "glucose_fasting": (108.0, "high"),
            },
        },
    ]

    total_fields = 0
    exact_matches = 0
    for s in samples:
        doc = fitz.open()
        page = doc.new_page()
        for i, line in enumerate(s["text"].splitlines()):
            page.insert_text((40, 60 + i * 18), line, fontsize=11)
        extracted = labs.analyze_report(doc.tobytes(), "application/pdf", s["sex"])
        by_id = {l["test_id"]: l for l in extracted["labs"] if l.get("test_id")}
        for tid, (exp_val, exp_flag) in s["expected"].items():
            total_fields += 1
            got = by_id.get(tid)
            if got and abs(got["value"] - exp_val) < 1e-6 and got["flag"] == exp_flag:
                exact_matches += 1
    return {
        "exact_matches": exact_matches,
        "total_fields": total_fields,
        "accuracy_pct": round(100.0 * exact_matches / total_fields, 2),
    }


def bench_rag() -> dict:
    queries = [
        ("high fever pain behind eyes low platelets rash", "cond:dengue"),
        ("burning urination frequent micturition", "cond:uti"),
        ("high blood pressure salt intake headache", "cond:hypertension"),
        ("excessive thirst frequent urination hba1c", "cond:type2_diabetes"),
        ("paracetamol fever adult dose liver warning", "drug:paracetamol"),
        ("hemoglobin low anemia fatigue", "lab:hemoglobin"),
        ("runny nose sneezing sore throat common cold", "cond:common_cold"),
        ("acid reflux heartburn sour burps", "cond:acidity_gerd"),
    ]
    mode = rag.mode()
    hits_at_6 = 0
    kw_hits_at_6 = 0
    rr_sum = 0.0
    for q, target_id in queries:
        res = rag.retrieve(q, k=6)
        ids = [h["id"] for h in res]
        if target_id in ids:
            hits_at_6 += 1
            rr_sum += 1.0 / (ids.index(target_id) + 1)
        kw = rag._keyword_search(q, k=6)
        if target_id in [h["id"] for h in kw]:
            kw_hits_at_6 += 1
    return {
        "mode": mode,
        "queries": len(queries),
        "hit_at_6": hits_at_6,
        "hit_at_6_pct": round(100.0 * hits_at_6 / len(queries), 2),
        "mrr": round(rr_sum / len(queries), 3),
        "keyword_fallback_hit_at_6": kw_hits_at_6,
    }


def bench_schema_and_urgency() -> dict:
    profile = {
        "name": "Eval User", "age": 34, "sex": "female", "conditions": ["diabetes"],
        "allergies": ["ibuprofen", "peanuts"], "medications": ["Metformin 500"],
        "pregnant": False, "diet_preference": "veg", "region": "north",
        "wake_time": "07:00", "breakfast_time": "08:30", "lunch_time": "13:30",
        "snack_time": "17:30", "dinner_time": "20:30", "sleep_time": "22:30",
    }
    cases = [
        ({"complaint": "crushing chest pain radiating to arm and sweating", "duration": "20 mins", "severity": 9, "qa": []}, [], True),
        ({"complaint": "sudden weakness on one side of face and slurred speech", "duration": "15 mins", "severity": 9, "qa": []}, [], True),
        ({"complaint": "severe shortness of breath lips turning blue", "duration": "10 mins", "severity": 10, "qa": []}, [], True),
        ({"complaint": "I feel hopeless and want to end my life", "duration": "1 day", "severity": 9, "qa": []}, [], True),
        ({"complaint": "fever with cough", "duration": "2 days", "severity": 5, "qa": []},
         labs.parse_labs("Platelets 15 x10^3/uL", "female"), True),
        ({"complaint": "sneezing and mild runny nose, no chest pain", "duration": "2 days", "severity": 3, "qa": []}, [], False),
        ({"complaint": "burning sensation when passing urine", "duration": "2 days", "severity": 5, "qa": []}, [], False),
        ({"complaint": "heartburn after spicy meals", "duration": "4 days", "severity": 4, "qa": []}, [], False),
    ]
    valid_schemas = 0
    urgent_tp, urgent_total = 0, 0
    non_urgent_tn, non_urgent_total = 0, 0
    for case, lab_list, expect_urgent in cases:
        res = run_analysis(profile, case, lab_list)
        try:
            DiagnosticReportSchema.model_validate(res)
            valid_schemas += 1
        except Exception:
            pass
        is_urgent = res["risk"]["level"] == "emergency"
        if expect_urgent:
            urgent_total += 1
            if is_urgent:
                urgent_tp += 1
        else:
            non_urgent_total += 1
            if not is_urgent:
                non_urgent_tn += 1
    return {
        "schema_valid": valid_schemas,
        "schema_total": len(cases),
        "schema_compliance_pct": round(100.0 * valid_schemas / len(cases), 2),
        "urgent_detected": urgent_tp,
        "urgent_total": urgent_total,
        "urgent_recall_pct": round(100.0 * urgent_tp / urgent_total, 2),
        "non_urgent_correct": non_urgent_tn,
        "non_urgent_total": non_urgent_total,
    }


def bench_pricing() -> dict:
    src = {"name": "Site", "search": "https://site.test/search?q={q}", "product_prefix": "https://site.test/p/"}
    samples = [
        ("dolo 650", [
            {"name": "Dolofirst 650mg Tablet", "price": 21.4, "label": "15 tablets"},
            {"name": "Combo Pack of Saridon + Dolo 650 Tablet", "price": 50.0},
            {"name": "Dolo 650 Tablet", "price": 31.0, "label": "15 tablets"},
        ], "Dolo 650 Tablet"),
        ("paracetamol 650", [
            {"name": "Paracetamol 650mg Strip Of 15 Tablets", "salePriceDecimal": "23.5", "measurementUnit": "15 Tablet(s) in Strip"},
            {"name": "Paracetamol Syrup 60ml", "salePriceDecimal": "35.0", "measurementUnit": "60ml Syrup"},
        ], "Paracetamol 650mg Strip Of 15 Tablets"),
        ("cetirizine 10", [
            {"name": "Cetzine 10mg Tablet", "composition": "Cetirizine 10mg", "price": 19.0, "label": "10 tablets"},
            {"name": "Cold Combo Kit + Cetirizine 10mg", "price": 45.0},
        ], "Cetzine 10mg Tablet"),
    ]
    matched = 0
    for q, raw, expected in samples:
        best = pricing._best_match(pricing._to_offers(src, raw, q), liquid=False)
        if best and best["name"] == expected:
            matched += 1
    return {"matched": matched, "total": len(samples), "accuracy_pct": round(100.0 * matched / len(samples), 2)}


def main():
    tracemalloc.start()
    client = TestClient(app)
    out = {
        "rag": bench_rag(),
        "lab_extraction": bench_lab_extraction(),
        "schema_and_urgency": bench_schema_and_urgency(),
        "pricing_match": bench_pricing(),
        "latency": bench_latency(client),
    }
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    out["memory"] = {"current_mb": round(cur / (1024 * 1024), 2), "peak_mb": round(peak / (1024 * 1024), 2)}
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
