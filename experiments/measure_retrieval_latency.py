"""补充测量：把不同知识库规模、不同 top_k 下的 Chroma 检索耗时写入 perf_measure.json。"""
import json
import os
import statistics
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND))
os.chdir(BACKEND)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from services.rag_service import embed_texts, get_chroma_client  # noqa: E402

BENCH = REPO / "experiments" / "benchmark_qa.json"
OUT = REPO / "experiments" / "data" / "perf_measure.json"


def main():
    bench = json.loads(BENCH.read_text(encoding="utf-8"))
    queries = [it["question"] for it in bench["in_kb"][:12]]
    embed_texts(["预热"])  # warm up model
    vecs = [embed_texts([q], as_query=True)[0] for q in queries[:10]]

    client = get_chroma_client()
    result = {}
    for col_name in ("test_experiment", "course_2"):
        col = client.get_collection(col_name)
        size = col.count()
        rows = {}
        for k in (3, 5, 8, 10):
            times = []
            for v in vecs:
                t0 = time.perf_counter()
                col.query(query_embeddings=[v], n_results=k, include=["documents"])
                times.append((time.perf_counter() - t0) * 1000)
            rows[str(k)] = round(statistics.median(times), 3)
        result[col_name] = {"chunks": size, "latency_ms": rows}
        print(f"{col_name} ({size} chunks): {rows}")

    data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    data["retrieval"] = result
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print("saved ->", OUT)


if __name__ == "__main__":
    main()
