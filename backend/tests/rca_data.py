"""Synthetic sales data with PLANTED causes, so the engine's findings can be checked against a known right answer."""
import numpy as np
import pandas as pd

REGIONS = ["North", "South", "East", "West"]
PRODUCTS = ["Alpha", "Beta", "Gamma", "Delta", "Epsilon"]


def make_sales(plant: str | None = None, months: int = 30, seed: int = 11, per_day: int = 6) -> pd.DataFrame:
    """Daily orders over `months` months ending 2024-12-31 (or earlier for 'incomplete').

    plant: None | 'segment_drop' (South collapses in the last month) | 'outlier' (one huge order in the previous month)
           | 'gap' (10 days of data missing in the last month) | 'seasonal' (strong Dec/Jan swing every year)
           | 'discount' (heavy discounting in the last month cuts revenue per unit) | 'price' (alias of discount)
    """
    rng = np.random.default_rng(seed)
    end = pd.Timestamp("2024-12-31")
    days = pd.date_range(end - pd.DateOffset(months=months) + pd.Timedelta(days=1), end, freq="D")
    rows = []
    last_month = end.to_period("M")
    for day in days:
        m = day.to_period("M")
        n = per_day
        season = 1.0
        if plant == "seasonal":
            season = {12: 1.9, 1: 0.55}.get(day.month, 1.0)
        for _ in range(int(max(1, round(n * season)))):
            region = rng.choice(REGIONS, p=[.3, .25, .25, .2])
            product = rng.choice(PRODUCTS)
            units = int(rng.integers(1, 8))
            price = {"Alpha": 40, "Beta": 55, "Gamma": 70, "Delta": 90, "Epsilon": 120}[product] * rng.uniform(.9, 1.1)
            disc = float(rng.choice([0, 0, 0.05, 0.1]))
            if plant in ("discount", "price") and m == last_month:
                disc = float(rng.choice([0.3, 0.4, 0.5]))
            if plant == "segment_drop" and m == last_month and region == "South" and rng.random() < 0.8:
                continue                                  # South loses 80% of its orders in the last month
            rev = units * price * (1 - disc)
            cost = units * price * 0.55
            rows.append((day, region, product, units, round(rev, 2), round(cost, 2), disc))
    df = pd.DataFrame(rows, columns=["order_date", "region", "product", "units", "revenue", "cost", "discount"])
    if plant == "outlier":
        prev = last_month - 1
        i = df.index[df["order_date"].dt.to_period("M") == prev][3]
        df.loc[i, ["revenue", "units"]] = [df["revenue"].sum() * 0.012, 40]
    if plant == "gap":
        df = df[~((df["order_date"].dt.to_period("M") == last_month) & (df["order_date"].dt.day.between(8, 17)))]
    return df.reset_index(drop=True)
