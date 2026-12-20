"""Generate the shared TYPO3 JSON payload; never edit or upload the workbook."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import urllib.parse

from registry import CATEGORIES, download_excel, read_registry

# Keep the IDs and colors used by the existing TYPO3 catalogues.
GROUPS = [
    {"id": "history", "label": "Ιστορία & αρχεία", "color": "#7d6c4a"},
    {"id": "ancient", "label": "Αρχαίο δράμα", "color": "#a24c39"},
    {"id": "performance", "label": "Σκηνή & επιτέλεση", "color": "#385f5a"},
    {"id": "education", "label": "Θέατρο & εκπαίδευση", "color": "#526b99"},
    {"id": "society", "label": "Κοινωνία & πολιτισμός", "color": "#8a647d"},
    {"id": "digital", "label": "Μέσα & τεχνολογία", "color": "#74834e"},
]
GROUP_ID = {group["label"]: group["id"] for group in GROUPS}
assert tuple(GROUP_ID) == CATEGORIES

def year(value):
    if not value:
        return None
    if not re.fullmatch(r"[0-9]{4}(?:\.0+)?", value):
        raise ValueError("Invalid year in a public record.")
    y = int(float(value))
    if not 1900 <= y <= 2100:
        raise ValueError("Year outside the accepted range (1900–2100).")
    return y

def public_links(row):
    if not row["link"]:
        return []
    parts = urllib.parse.urlsplit(row["link"])
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("Invalid public dissertation URL.")
    return [{"label": row["repository"] or "Διατριβή", "url": row["link"]}]

def make_suggestions(labeled, titles):
    """Rank categories with the evaluated MiniLM classifier; scores are not calibrated."""
    if not titles:
        return []
    import torch
    import numpy as np
    from sentence_transformers import SentenceTransformer
    from check_classifier import MODEL, REVISION, classifier

    counts = Counter(row["category"] for row in labeled)
    if any(counts[c] < 2 for c in CATEGORIES):
        raise ValueError("Insufficient labeled public examples for one or more categories.")
    torch.set_num_threads(2)
    model = SentenceTransformer(
        MODEL, revision=REVISION, device="cpu", trust_remote_code=False,
        model_kwargs={"use_safetensors": True},
    )
    vectors = model.encode(
        [r["title"] for r in labeled] + list(titles),
        batch_size=16, normalize_embeddings=True,
        convert_to_numpy=True, show_progress_bar=False,
    )
    n = len(labeled)
    clf = classifier().fit(vectors[:n], [r["category"] for r in labeled])
    probabilities = clf.predict_proba(vectors[n:])
    results = []
    for scores in probabilities:
        order = np.argsort(scores)[::-1][:2]
        results.append([
            {"group": GROUP_ID[str(clf.classes_[i])], "score": round(float(scores[i]), 4)}
            for i in order
        ])
    return results

def build_payload(rows, exercise_ai=False):
    """Only records flagged Ναι are ever exported or used for training."""
    public = [r for r in rows if r["published"]]
    if not public:
        raise ValueError("No approved public records.")
    labeled = [r for r in public if r["category"]]
    pending = [r for r in public if not r["category"]]
    # Fictional titles exercise the inference path without changing the source workbook.
    probes = [
        "Η πρόσληψη της Αντιγόνης του Σοφοκλή στη σύγχρονη σκηνή",
        "Θεατρική αγωγή και συμπεριληπτική διδασκαλία στο δημοτικό σχολείο",
        "Ψηφιακές παραστάσεις και εικονική πραγματικότητα στις παραστατικές τέχνες",
    ] if exercise_ai else []
    suggestions = make_suggestions(labeled, [r["title"] for r in pending] + probes)
    pending_by_id = {row["id"]: ranked for row, ranked in zip(pending, suggestions)}
    items = []
    for row in public:
        start, end = year(row["start_year"]), year(row["completion_year"])
        if start is not None and end is not None and end < start:
            raise ValueError("Completion year precedes start year.")
        links = public_links(row)
        if row["category"]:
            group = GROUP_ID[row["category"]]
            classification = {"source": "excel", "review_required": False}
        else:
            ranked = pending_by_id[row["id"]]
            group = ranked[0]["group"]
            classification = {
                "source": "ai-suggestion",
                "review_required": True,
                "suggestions": ranked,
            }
        items.append({
            "id": row["id"], "name": row["name"], "title": row["title"],
            "status": row["status"], "group": group,
            "year": end if row["status"] == "completed" else start,
            "startYear": start, "completionYear": end,
            "supervisor": row["supervisor"], "committee": row["committee"],
            "supervisorOriginal": row["supervisor"],
            "links": links,
            "classification": classification,
        })
    payload = {"schemaVersion": 1, "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"), "groups": GROUPS, "items": items}
    for number, ranked in enumerate(suggestions[len(pending):], 1):
        # Fictional test cases only. Never log actual register titles, names or URLs.
        print(f"Fictional example {number}: {ranked[0]['group']} / {ranked[1]['group']} (scores {ranked[0]['score']:.2f} / {ranked[1]['score']:.2f})")
    return payload

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workbook", type=Path, help="Local XLSX for offline testing")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--exercise-ai", action="store_true")
    args = parser.parse_args()
    rows = read_registry(args.workbook.read_bytes() if args.workbook else download_excel())
    payload = build_payload(rows, exercise_ai=args.exercise_ai)
    items = payload["items"]
    assert len(items) == sum(r["published"] for r in rows)
    assert len({i["id"] for i in items}) == len(items)
    assert all(i["group"] in {g["id"] for g in GROUPS} for i in items)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(args.output.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(args.output)
    by_status = Counter(item["status"] for item in items)
    by_group = Counter(item["group"] for item in items)
    print(f"Approved public records: {len(items)}; active: {by_status['active']}; completed: {by_status['completed']}")
    print(f"Retained Excel classifications: {sum(i['classification']['source'] == 'excel' for i in items)}")
    print(f"AI suggestions requiring review: {sum(i['classification']['review_required'] for i in items)}")
    print(f"Dissertation links: {sum(len(i['links']) for i in items)}")
    for group in GROUPS:
        print(f"{group['label']}: {by_group[group['id']]}")
    print("JSON created and validated. No data has been uploaded or published by this script.")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Row indices and explicitly sanitized errors only; never log workbook contents or sharing tokens.
        safe = ("Registry validation failed:", "ONEDRIVE_EXCEL_URL", "SharePoint", "Expected an HTTPS", "Download is not", "Registry has no", "Invalid year", "Year outside", "Invalid public dissertation", "No approved", "Insufficient labeled", "Completion year")
        if isinstance(exc, (ValueError, RuntimeError)) and str(exc).startswith(safe):
            raise SystemExit(str(exc)) from None
        raise SystemExit(f"Registry build failed ({type(exc).__name__}).") from None
