"""Manual, non-publishing evaluation of title-only thematic classification."""
from collections import Counter
import os
import sys
import unicodedata

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, classification_report, f1_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import make_pipeline

from registry import CATEGORIES, download_excel, read_registry

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"

def grouped_title(title):
    return "".join(c for c in unicodedata.normalize("NFKC", title.casefold()) if c.isalnum())

def classifier():
    return LogisticRegression(C=10.0, class_weight="balanced", max_iter=2000, random_state=42)

def metrics(name, truth, prediction):
    print(f"\n{name}:")
    print(f"Agreement with existing labels: {accuracy_score(truth, prediction):.1%}")
    print(f"Macro F1: {f1_score(truth, prediction, labels=list(CATEGORIES), average='macro', zero_division=0):.3f}")
    print(classification_report(truth, prediction, labels=list(CATEGORIES), zero_division=0))

def main():
    rows = read_registry(download_excel())
    labeled = [r for r in rows if r["published"] and r["category"]]
    titles = np.array([r["title"] for r in labeled])
    labels = np.array([r["category"] for r in labeled])
    groups = np.array([grouped_title(t) for t in titles])
    counts = Counter(labels)
    print(f"Total registry records: {len(rows)}")
    print(f"Public labeled records used for evaluation: {len(labeled)}")
    for category in CATEGORIES:
        print(f"{category}: {counts[category]}")
    folds = min(5, *(len(set(groups[labels == c])) for c in CATEGORIES))
    if folds < 2:
        raise SystemExit("Not enough distinct labeled examples in all categories.")
    splitter = StratifiedGroupKFold(n_splits=folds, shuffle=True, random_state=42)
    splits = list(splitter.split(titles, labels, groups))
    print(f"Validation: {folds} stratified, title-grouped folds.")
    print("Existing classifications are provisional reference labels, not independent gold-standard annotations.")

    # Baseline: Greek-friendly character n-grams, fitted separately inside each fold.
    baseline_predictions = np.empty(len(labels), dtype=object)
    for training, testing in splits:
        pipe = make_pipeline(
            TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=1, sublinear_tf=True),
            classifier(),
        )
        pipe.fit(titles[training], labels[training])
        baseline_predictions[testing] = pipe.predict(titles[testing])
    metrics("Character TF-IDF baseline", labels, baseline_predictions)

    if "--baseline-only" in sys.argv:
        return

    # Inference happens locally on the GitHub runner. Only model weights are downloaded.
    import torch
    from sentence_transformers import SentenceTransformer
    torch.set_num_threads(2)
    model = SentenceTransformer(
        MODEL, revision=REVISION, device="cpu", trust_remote_code=False,
        model_kwargs={"use_safetensors": True},
    )
    vectors = model.encode(
        titles.tolist(), batch_size=16, normalize_embeddings=True,
        convert_to_numpy=True, show_progress_bar=False,
    )
    semantic_predictions = np.empty(len(labels), dtype=object)
    for training, testing in splits:
        clf = classifier().fit(vectors[training], labels[training])
        semantic_predictions[testing] = clf.predict(vectors[testing])
    metrics("Multilingual MiniLM + logistic regression", labels, semantic_predictions)
    print("No changes to workbook; no JSON publication; no individual titles or names logged.")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # The registry helper uses deliberately sanitized errors. Other exceptions
        # are reported by type only to prevent accidental exposure in public logs.
        if isinstance(exc, (ValueError, RuntimeError)) and str(exc).startswith(("Registry validation failed:", "ONEDRIVE_EXCEL_URL", "SharePoint", "Expected an HTTPS", "Download is not", "Registry has no")):
            raise SystemExit(str(exc)) from None
        raise SystemExit(f"Classifier test failed ({type(exc).__name__}).") from None
