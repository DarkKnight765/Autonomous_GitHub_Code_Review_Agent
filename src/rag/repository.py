"""Per-repository, immutable blob index with source citations and caller checks."""

from __future__ import annotations

import ast
import hashlib
import math
import os
import re
from collections import Counter
from functools import lru_cache
from pathlib import PurePosixPath

SOURCE = {
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".php",
    ".rb",
    ".cs",
    ".cpp",
    ".c",
    ".h",
    ".swift",
    ".sql",
}
SKIP = {
    "node_modules",
    "dist",
    "build",
    "vendor",
    ".git",
    ".venv",
    "venv",
    "generated",
    "__pycache__",
}
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
NOISE = set(
    "from import function def class this that return self true false none const let var for with pass else try and not async await diff changes file int str float bool list dict tuple test_mock".split()
)


def eligible(path: str):
    p = PurePosixPath(path)
    return (
        p.suffix.lower() in SOURCE
        and not SKIP.intersection(p.parts)
        and not p.name.endswith((".min.js", ".d.ts"))
        and not p.name.startswith(".")
    )


def identifiers(text):
    return [w for w in IDENTIFIER.findall(text) if w.lower() not in NOISE]


def symbols(path, source):
    """Line locations for declarations, imports and calls; never execute PR code."""
    lines = set()
    if path.endswith(".py"):
        try:
            for node in ast.walk(ast.parse(source)):
                if isinstance(
                    node,
                    (
                        ast.FunctionDef,
                        ast.AsyncFunctionDef,
                        ast.ClassDef,
                        ast.Call,
                        ast.Import,
                        ast.ImportFrom,
                    ),
                ):
                    lines.add(node.lineno)
        except (SyntaxError, ValueError, RecursionError):
            pass
    elif path.endswith((".ts", ".tsx", ".js", ".jsx")):
        import tree_sitter_javascript as js
        import tree_sitter_typescript as ts
        from tree_sitter import Language, Parser

        language = (
            ts.language_tsx
            if path.endswith(".tsx")
            else (ts.language_typescript if path.endswith(".ts") else js.language)
        )
        stack = [Parser(Language(language())).parse(source.encode()).root_node]
        while stack:
            node = stack.pop()
            if node.type in {
                "function_declaration",
                "class_declaration",
                "method_definition",
                "call_expression",
                "import_statement",
                "arrow_function",
            }:
                lines.add(node.start_point.row + 1)
            stack.extend(node.named_children)
    return lines


def passages(path, code):
    lines = code.splitlines()
    anchors = sorted(symbols(path, code))
    start = 1
    while start <= len(lines):
        end = min(start + 32, len(lines) + 1)
        # Prefer to split before a declaration or call near the boundary.
        if end <= len(lines):
            end = max((n for n in anchors if start + 20 <= n <= end), default=end)
        value = "\n".join(lines[start - 1 : end - 1])[:2200]
        if value.strip():
            yield {"path": path, "line": start, "text": value}
        start = end


@lru_cache(maxsize=1)
def mini_model():
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer("all-MiniLM-L6-v2", local_files_only=True, device="cpu")


def embed(texts, mode):
    if not texts:
        return []
    if mode == "minilm":
        return (
            mini_model().encode(texts, normalize_embeddings=True, show_progress_bar=False).tolist()
        )
    # Signed feature hashing gives the slim worker a bounded local code vector.
    vectors = []
    for text in texts:
        v = [0.0] * 384
        for name, count in Counter(identifiers(text.lower())).items():
            n = int.from_bytes(hashlib.blake2s(name.encode(), digest_size=4).digest(), "big")
            v[n % 384] += (1 if n & 1024 else -1) * (1 + math.log(count))
        norm = math.sqrt(sum(x * x for x in v)) or 1
        vectors.append([round(x / norm, 6) for x in v])
    return vectors


def retrieve(chunks, documents, mode, vector_scores=None):
    """Only rank snippets in the exact tree supplied by the caller."""
    result = {}
    vectors = embed([c["formatted"] for c in chunks], mode)
    for chunk, vector in zip(chunks, vectors):
        words = set(identifiers(chunk["formatted"]))
        scores = vector_scores(vector) if vector_scores else {}
        ranked = []
        for item in documents:
            if item["path"] == chunk["file_path"]:
                continue
            overlap = words.intersection(identifiers(item["text"]))
            if not any(len(w) > 4 for w in overlap) and mode != "minilm":
                continue
            cosine = scores.get(item["key"])
            if cosine is None:
                cosine = sum(a * b for a, b in zip(vector, item["vec"]))
            score = cosine + min(4, len(overlap)) * 0.18
            if score > 0.12:
                ranked.append((score, item))
        hits = []
        for _, item in sorted(ranked, key=lambda pair: -pair[0])[:4]:
            hits.append({k: item[k] for k in ("path", "line", "text")})
        result[chunk["file_path"]] = hits
    return result


def index_snapshot(repo, entries, read, database, chunks, mode="hash"):
    """entries is a complete tree of (path, blob SHA, bytes) at one PR head."""
    kind = "source-v2-" + mode
    entries = sorted(entries)
    keys = [
        hashlib.sha256(f"{path}:{sha}".encode()).hexdigest()
        for path, sha, size in entries
        if eligible(path) and size <= 100000
    ]
    saved = database.cached(repo, kind, keys[: int(os.getenv("INDEX_MAX_FILES", "350"))])
    added = {}
    docs = []
    count = total = skipped = 0
    limit = int(os.getenv("INDEX_MAX_FILES", "350"))
    for path, sha, size in entries:
        if not eligible(path):
            continue
        if size > 100000 or total + size > 4_000_000 or count >= limit:
            skipped += 1
            continue
        key = hashlib.sha256(f"{path}:{sha}".encode()).hexdigest()
        if key not in saved:
            code = read(path, sha)
            if not code:
                skipped += 1
                continue
            parts = list(passages(path, code))
            for i, p in enumerate(parts):
                p["key"] = key + "-" + str(i)
            added[key] = parts
        docs.extend(saved[key] if key in saved else added[key])
        total += size
        count += 1
    fresh = [p for parts in added.values() for p in parts]
    for part, v in zip(fresh, embed([p["text"] for p in fresh], mode)):
        part["vec"] = v
    rank = None
    if database.postgres:
        database.save_vectors(repo, kind, fresh)
        keys = [p["key"] for p in docs]

        def rank(v):
            return database.scores(repo, kind, keys, v)

        for p in fresh:
            del p["vec"]
    database.save_cache(repo, kind, added)
    hits = retrieve(chunks, docs, mode, rank)
    return hits, {
        "files": count,
        "reused": count - len(added),
        "skipped": skipped,
        "snippets": len(docs),
        "embedding": mode,
    }


def caller_breaks(path, source, added_lines, callers):
    """Prove missing arguments only for simple, directly imported Python functions."""
    if not path.endswith(".py"):
        return []
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return []
    module = path[:-3].replace("/", ".")
    problems = []
    for fn in tree.body:
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or fn.decorator_list:
            continue
        if fn.lineno not in added_lines:
            continue
        args = fn.args
        positional = args.posonlyargs + args.args
        required = [p.arg for p in positional[: len(positional) - len(args.defaults)]]
        required += [k.arg for k, d in zip(args.kwonlyargs, args.kw_defaults) if d is None]
        for hit in callers:
            if not hit["path"].endswith(".py"):
                continue
            try:
                caller = ast.parse(hit["text"])
            except (SyntaxError, ValueError, RecursionError):
                continue
            names = {
                a.asname or a.name
                for imp in caller.body
                if isinstance(imp, ast.ImportFrom)
                and not imp.level
                and imp.module
                and (module == imp.module or module == "src." + imp.module)
                for a in imp.names
                if a.name == fn.name
            }
            for call in ast.walk(caller):
                if (
                    not isinstance(call, ast.Call)
                    or not isinstance(call.func, ast.Name)
                    or call.func.id not in names
                ):
                    continue
                if any(isinstance(p, ast.Starred) for p in call.args) or any(
                    k.arg is None for k in call.keywords
                ):
                    continue
                if any(
                    (
                        isinstance(x, ast.Name)
                        and isinstance(x.ctx, ast.Store)
                        and x.id == call.func.id
                    )
                    or (isinstance(x, ast.arg) and x.arg == call.func.id)
                    for x in ast.walk(caller)
                ):
                    continue
                supplied = {p.arg for p in positional[: len(call.args)]} | {
                    k.arg for k in call.keywords
                }
                missing = [p for p in required if p not in supplied]
                if missing:
                    ref = f"{hit['path']}:{hit['line'] + call.lineno - 1}"
                    problems.append(
                        {
                            "file": path,
                            "line": fn.lineno,
                            "severity": "high",
                            "category": "bug",
                            "title": f"Caller of {fn.name} is missing a required argument",
                            "body": f"The call at `{ref}` omits `{', '.join(missing)}`. Update the caller or supply a default.",
                            "confidence": 0.97,
                            "reviewer": "signature",
                            "evidence": ref,
                        }
                    )
                    break
            if problems and problems[-1]["line"] == fn.lineno:
                break
    return problems
