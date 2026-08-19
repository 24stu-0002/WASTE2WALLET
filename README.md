# Waste2Wallet — UI/UX Refined Prototype

This version keeps the existing household/collector/municipality workflow and database-backed logic, while giving the application a much more intentional, friendly UI/UX.

## Run

```powershell
pip install -r requirements.txt
python -m streamlit run app.py
```

## Demo access

- Household: `9999999999`
- Collector: choose a collector from the login screen
- Municipality: `MUNICIPAL`

## Main workflow

**Household → QR → Collector verification → 25 weekly Green Points → monthly reward**

The interface now uses contextual questions, explanations, empty states, quick actions, progress indicators, and clearer role-specific workspaces instead of generic blank forms.

## Notes

- SQLite is used for persistent local prototype storage.
- Demo data is seeded on first run.
- AI waste classification is intentionally not faked; the current trusted verification is collector-based and the UI includes a clear integration roadmap for a real computer-vision model.
- Community dumping reports receive a small +5 incentive, separate from the weekly +25 segregation reward.
