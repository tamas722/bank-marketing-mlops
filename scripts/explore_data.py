import pandas as pd

df = pd.read_csv("data/bank_marketing.csv")
print("rows, cols:", df.shape)
print(df["y"].value_counts())
print("duplicates:", df.duplicated().sum())
for c in df.select_dtypes(exclude="number").columns:
    print(f"{c:12} unknown={(df[c] == 'unknown').sum():5}  categories={df[c].nunique()}")
print("pdays == 999:", (df["pdays"] == 999).sum())
print(df.describe().T[["min", "max"]])
n = int(len(df) * 0.7)
print("yes rate, first 70% / last 30%:", round((df.y[:n] == "yes").mean(), 3), round((df.y[n:] == "yes").mean(), 3))
print("euribor3m, first 70% / last 30%:", round(df.euribor3m[:n].mean(), 2), round(df.euribor3m[n:].mean(), 2))
