"""Small synthetic calibration set, separate from production profiles and listings."""

import json
import os
import time
from datetime import date
from oppbot.model import Listing, evaluate
from oppbot.profile import interests
from oppbot.semantic import THRESHOLD, chunks, worker

# Topic labels, including duties that never use an exact topic keyword.
CASES = [
    (
        True,
        "Risk Intern",
        "Build statistical models estimating borrower defaults and creditworthiness.",
    ),
    (
        True,
        "Investment Intern",
        "Backtest equity signals and rebalance portfolios using systematic strategies.",
    ),
    (
        True,
        "Product Intern",
        "Run randomized trials to measure causal effects of changes to user retention.",
    ),
    (
        True,
        "Research Intern",
        "Train neural networks to classify images and evaluate model accuracy.",
    ),
    (
        True,
        "Platform Intern",
        "Detect suspicious card transactions using anomaly detection algorithms.",
    ),
    (
        True,
        "Markets Intern",
        "Price options and calculate implied volatility surfaces for derivatives.",
    ),
    (
        True,
        "Analytics Intern",
        "Develop statistical estimates of future demand from historical sales time series.",
    ),
    (
        True,
        "Search Intern",
        "Train ranking models and build recommendations for online shoppers.",
    ),
    (
        True,
        "Quantitative Research Intern",
        "Implement execution models for currency markets.",
    ),
    (True, "Data Science Intern", "Build forecasting tools for supply chains."),
    (True, "ML Intern", "Construct predictive models for finance."),
    (True, "Fintech Intern", "Build merchant payment systems."),
    (
        False,
        "Retail Intern",
        "Reconcile cash registers and count stock at closing time.",
    ),
    (False, "Facilities Intern", "Organise building repairs and plan maintenance."),
    (
        False,
        "Legal Intern",
        "Draft vendor agreements and review confidentiality clauses.",
    ),
    (
        False,
        "Finance Intern",
        "Prepare invoices and file expense claims. Equal opportunity employer in digital banking.",
    ),
    (
        False,
        "Business Intern",
        "Arrange travel and update internal contact lists. About us: systematic investing and derivatives pricing.",
    ),
    (
        False,
        "Operations Intern",
        "Reconcile incoming cheques and post daily ledger entries.",
    ),
    (
        False,
        "Recruitment Intern",
        "Interview job applicants and coordinate onboarding sessions.",
    ),
    (
        False,
        "Research Intern",
        "Study the history of architectural design in local museums.",
    ),
    (
        False,
        "Audit Intern",
        "Review balance sheet disclosures and complete annual account reconciliations.",
    ),
    (False, "Product Intern", "Design posters for new mobile banking features."),
    (
        False,
        "Administration Intern",
        "Maintain spreadsheets of office supply orders for the risk team.",
    ),
    (
        False,
        "Community Intern",
        "Write newsletters and organise volunteer events for a technology charity.",
    ),
]


def metrics(predictions):
    tp = sum(y and p for (y, _, _), p in zip(CASES, predictions))
    return (
        f"{tp}/{sum(predictions)} precision, {tp}/{sum(y for y, _, _ in CASES)} recall"
    )


def main():
    # Never read a configured database or use a deployment profile during calibration.
    os.environ["PROFILE_SOURCE"] = "environment"
    os.environ["MATCH_PROFILE"] = json.dumps(
        dict(
            version=2,
            university="ExampleU",
            ai_mode="smart",
            interests=["quantitative research", "data science", "ML", "fintech"],
            descriptions=[
                "Machine learning for credit risk, risk estimation and fraud prevention",
                "Forecast sales and customer demand with time series",
                "Statistical experimentation, recommendation algorithms and image classification",
                "Systematic trading and options pricing",
            ],
            graduation_year=2033,
            windows=[dict(type="summer", start="2031-05", end="2031-08")],
        )
    )
    items = [
        Listing(
            t, "Example", f"https://example.org/{i}", "", d, "Singapore", "internship"
        )
        for i, (_, t, d) in enumerate(CASES)
    ]
    verdicts = [evaluate(item, "employer", date(2030, 12, 1)) for item in items]
    start = time.monotonic()
    values, _ = worker(interests(), [chunks(i) for i in items], [], 45)
    print(f"CPU including worker startup {time.monotonic() - start:.2f}s")
    rules = [bool(v) for v in verdicts]
    print("rules", metrics(rules))
    for threshold in sorted({0.35, 0.4, 0.41, 0.42, 0.45, 0.5, THRESHOLD}):
        hybrid = [
            r or (r is not None and score >= threshold)
            for r, score in zip(verdicts, values)
        ]
        print(
            "hybrid",
            threshold,
            metrics(hybrid),
            "added valid",
            sum(y and h and not r for (y, _, _), h, r in zip(CASES, hybrid, rules)),
        )


if __name__ == "__main__":
    main()
