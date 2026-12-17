"""Retrieval index: text processing, build/status/search, freshness, backends (W1b).

All corpora live in temporary git repositories (``_retrieval_fixtures``);
nothing here reads or writes the real repository ``.cosmos``.
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib
import importlib.util
import io
import json
import os
import sqlite3
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:  # unittest discover -s runtime/tests
    import _retrieval_fixtures as fx
except ImportError:  # dotted import
    from runtime.tests import _retrieval_fixtures as fx

from tools.cosmos_retrieval import embedders, index, text, vectors
from tools.cosmos_retrieval.embedders import LexicalEmbedder, OnnxEmbedder, RetrievalConfigError, select_embedder
from tools.cosmos_retrieval.index import IndexMissingError, RetrievalError, build_index, search, status

REPO_ROOT = Path(__file__).resolve().parents[2]
CLEAN_ENV = {embedders.MODEL_DIR_ENV: "", vectors.DISABLE_SQLITE_VEC_ENV: ""}


def _clean_env() -> mock._patch:
    env = {k: v for k, v in os.environ.items() if k not in CLEAN_ENV}
    return mock.patch.dict(os.environ, env, clear=True)


class TextProcessingTests(unittest.TestCase):
    def test_tokenize_splits_identifiers_and_adds_compounds(self) -> None:
        terms = text.tokenize("def on_session_start(sessionStart): HTTPServer")
        for expected in ("session", "start", "sessionstart", "http", "server", "httpserver"):
            self.assertIn(expected, terms)
        self.assertNotIn("def", terms)

    def test_stemmer_conflates_common_forms(self) -> None:
        self.assertEqual(text.stem("verified"), "verify")
        self.assertEqual(text.stem("verification"), "verify")
        self.assertEqual(text.stem("hooks"), "hook")
        self.assertEqual(text.stem("chained"), "chain")
        self.assertEqual(text.stem("running"), "run")
        self.assertEqual(text.stem("status"), "status")

    def test_redaction_removes_secrets_and_preserves_lines(self) -> None:
        source = (
            "line one\n"
            "api_key = 'abcdefghijklmnop1234'\n"
            "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\nAAAA\n-----END RSA PRIVATE KEY-----\n"
            "Bearer tokens are described here\n"
            "contact: someone@example.org\n"
        )
        redacted, count = text.redact(source)
        self.assertEqual(redacted.count("\n"), source.count("\n"))
        self.assertNotIn("abcdefghijklmnop1234", redacted)
        self.assertNotIn("MIIEow", redacted)
        self.assertNotIn("someone@example.org", redacted)
        self.assertIn("Bearer tokens are described here", redacted)  # prose is not a credential
        self.assertGreaterEqual(count, 3)
        for benign in ("01990000-0003-7000-8000-000000000001", "task-model-replacement-plan"):
            self.assertEqual(text.redact(benign), (benign, 0))
        self.assertEqual(text.redact("card 4111 1111 1111 1111.")[1], 1)
        self.assertEqual(text.redact("key=sk-abcdefghijklmnop")[0], "key=[REDACTED]")

    def test_sensitive_paths(self) -> None:
        for path in (".env", "config/.env.production", "certs/server.pem", "home/id_rsa"):
            self.assertTrue(text.is_sensitive_path(path), path)
        self.assertFalse(text.is_sensitive_path("docs/environment.md"))

    def test_symbol_extraction_ported_patterns(self) -> None:
        cases = {
            ("def compute_score(value):", ".py"): "compute_score",
            ("    async def fetch(self):", ".py"): "fetch",
            ("class Scorer:", ".py"): "Scorer",
            ("export async function loadWorld(root) {", ".ts"): "loadWorld",
            ("export const buildIndex = (root) => {", ".ts"): "buildIndex",
            ("export interface Receipt {", ".ts"): "Receipt",
            ("## Ledger design", ".md"): "Ledger design",
        }
        for (line, ext), expected in cases.items():
            self.assertEqual(text.extract_symbol(line, ext), expected, line)
        self.assertIsNone(text.extract_symbol("x = compute_score(1)", ".py"))

    def test_chunks_cover_file_with_exact_line_ranges(self) -> None:
        lines = []
        for i in range(8):
            lines += [f"def function_{i}(x):", f'    """Doc {i}."""'] + [f"    y = x + {j}" for j in range(10)] + ["", ""]
        chunks = text.chunk_lines(lines, ".py", max_lines=30, min_lines=12)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(chunks[0].start_line, 1)
        self.assertEqual(chunks[-1].end_line, len(lines))
        for chunk in chunks:
            self.assertEqual(chunk.text, "\n".join(lines[chunk.start_line - 1 : chunk.end_line]))
            self.assertTrue(chunk.text.startswith("def function_"), chunk.text[:30])
        self.assertEqual(chunks[0].symbols[0], "function_0")

    def test_hard_cut_chunks_overlap_and_terminate(self) -> None:
        lines = [f"word{i} filler text" for i in range(500)]
        chunks = text.chunk_lines(lines, ".txt", max_lines=50, min_lines=10, overlap=4)
        self.assertEqual(chunks[-1].end_line, 500)
        for previous, current in zip(chunks, chunks[1:]):
            self.assertLessEqual(current.start_line, previous.end_line + 1)
            self.assertGreater(current.start_line, previous.start_line)


class _RepoTestCase(unittest.TestCase):
    files: dict[str, str | bytes] | None = None

    def setUp(self) -> None:
        env = _clean_env()
        env.start()
        self.addCleanup(env.stop)
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-retrieval-")
        self.addCleanup(self._tmp.cleanup)
        self.root = fx.make_repo(self._tmp.name, self.files)


class GoldenQueryTests(_RepoTestCase):
    def test_golden_queries_rank_expected_file_first(self) -> None:
        build_index(self.root)
        for query, expected in fx.GOLDEN_QUERIES:
            with self.subTest(query=query):
                report = search(self.root, query, limit=5)
                self.assertTrue(report["results"], query)
                self.assertEqual(report["results"][0]["path"], expected)
                self.assertEqual(report["results"][0]["backend"], "bm25-lexical")

    def test_result_line_ranges_match_working_tree(self) -> None:
        build_index(self.root)
        report = search(self.root, "verify receipt digest mismatch", limit=3, max_chars=None)
        top = report["results"][0]
        lines = (self.root / top["path"]).read_text(encoding="utf-8").splitlines()
        self.assertEqual(top["snippet"], "\n".join(lines[top["start_line"] - 1 : top["end_line"]]))
        self.assertIn("verify_receipt", top["symbols"])

    def test_exact_path_query_ranks_that_file_first(self) -> None:
        build_index(self.root)
        report = search(self.root, "src/scorer.py")
        self.assertEqual(report["results"][0]["path"], "src/scorer.py")
        self.assertIn("exact_path", report["results"][0]["matched_by"])
        report = search(self.root, "../outside/secret.txt")  # never escapes the index
        self.assertTrue(all(not r["path"].startswith("..") for r in report["results"]))

    def test_symbol_boost_finds_definition(self) -> None:
        build_index(self.root)
        report = search(self.root, "compute_score")
        self.assertEqual(report["results"][0]["path"], "src/scorer.py")
        self.assertEqual(report["results"][0]["start_line"], 1)


class StatusAndFreshnessTests(_RepoTestCase):
    def test_status_before_build_reports_missing_without_writing(self) -> None:
        report = status(self.root)
        self.assertFalse(report["exists"])
        self.assertFalse(report["healthy"])
        self.assertIn("retrieval build", report["hint"])
        self.assertFalse((self.root / ".cosmos").exists())
        with self.assertRaises(IndexMissingError):
            search(self.root, "anything")
        self.assertFalse((self.root / ".cosmos").exists())

    def test_status_reports_required_fields(self) -> None:
        built = build_index(self.root)
        report = status(self.root)
        head = fx.git(self.root, "rev-parse", "HEAD").stdout.strip()
        self.assertTrue(report["exists"])
        self.assertEqual(report["indexed_files"], len(fx.GOLDEN_CORPUS))
        self.assertEqual(report["index_commit"], head)
        self.assertEqual(report["head"], head)
        self.assertFalse(report["stale"])
        self.assertTrue(report["healthy"])
        self.assertEqual(report["retrieval_backend"], "bm25-lexical")
        self.assertFalse(report["embedder"]["semantic"])
        self.assertIn("not semantic", report["embedder"]["label"])
        self.assertTrue(report["vector_backend"].startswith("not used"))
        self.assertEqual(built["selection"]["requested"], "auto")
        self.assertIn("dense backend unavailable", built["selection"]["reason"])
        self.assertEqual(Path(report["index_path"]), self.root / ".cosmos" / "retrieval" / "index.sqlite3")

    def test_incremental_build_by_content_hash(self) -> None:
        first = build_index(self.root)
        self.assertEqual(first["counts"]["indexed"], len(fx.GOLDEN_CORPUS))
        second = build_index(self.root)
        self.assertEqual(second["counts"].get("indexed", 0), 0)
        self.assertEqual(second["counts"]["unchanged"], len(fx.GOLDEN_CORPUS))

        # Touch without content change: still unchanged, and not reported stale.
        target = self.root / "docs" / "distractor.md"
        os.utime(target, None)
        target.write_text(target.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        self.assertFalse(status(self.root)["stale"])

        target.write_text("# Release notes\n\nNow about quantum widgets.\n", encoding="utf-8", newline="\n")
        stale = status(self.root)
        self.assertTrue(stale["stale"])
        self.assertEqual(stale["freshness"]["changed"], 1)
        self.assertTrue(stale["freshness"]["commit_matches_head"])
        self.assertIn("docs/distractor.md", stale["freshness"]["sample"])
        self.assertTrue(search(self.root, "quantum widgets")["freshness"]["stale"])

        third = build_index(self.root)
        self.assertEqual(third["counts"]["indexed"], 1)
        self.assertEqual(search(self.root, "quantum widgets")["results"][0]["path"], "docs/distractor.md")

    def test_new_commit_flags_stale_until_rebuilt(self) -> None:
        build_index(self.root)
        fx.write_files(self.root, {"docs/new.md": "# New\n\nzebra crossing protocol\n"})
        fx.commit_all(self.root, "add new doc")
        report = status(self.root)
        self.assertTrue(report["stale"])
        self.assertFalse(report["freshness"]["commit_matches_head"])
        self.assertEqual(report["freshness"]["added"], 1)
        self.assertTrue(any("!= HEAD" in reason for reason in report["stale_reasons"]))
        build_index(self.root)
        report = status(self.root)
        self.assertFalse(report["stale"])
        self.assertEqual(search(self.root, "zebra crossing")["results"][0]["path"], "docs/new.md")

    def test_untracked_files_are_not_indexed_and_removed_files_are_dropped(self) -> None:
        build_index(self.root)
        fx.write_files(self.root, {"scratch/untracked.md": "platypus notes\n"})
        self.assertEqual(search(self.root, "platypus")["results"], [])
        fx.git(self.root, "rm", "-q", "docs/obligations.md")
        fx.commit_all(self.root, "remove")
        self.assertEqual(status(self.root)["freshness"]["removed"], 1)
        result = build_index(self.root)
        self.assertEqual(result["counts"]["removed"], 1)
        self.assertNotIn("docs/obligations.md", [r["path"] for r in search(self.root, "obligation ledger")["results"]])

    def test_not_a_git_repository_is_an_explicit_error(self) -> None:
        plain = Path(self._tmp.name) / "plain"
        plain.mkdir()
        with self.assertRaises(RetrievalError):
            build_index(plain)
        with self.assertRaises(RetrievalError):
            status(plain)

    def test_search_does_not_modify_the_index(self) -> None:
        build_index(self.root)
        path = self.root / ".cosmos" / "retrieval" / "index.sqlite3"
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        search(self.root, "session start hook")
        status(self.root)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)


class ExclusionTests(_RepoTestCase):
    files = {
        "README.md": "# Demo\n\naardvark documentation\n",
        ".env": "SECRET_TOKEN=aardvark\n",
        "keys/deploy.pem": "aardvark key material\n",
        "data/blob.dat": b"\x00\x01aardvark\x00",
        "assets/logo.png": b"\x89PNG aardvark",
        "big/generated.txt": "aardvark " * 60000,
        "logs/events.jsonl": '{"aardvark": 1}\n',
        "src/config.py": "API_KEY = 'sk-abcdefghijklmnopqrstuv'\nowner = 'aardvark'\n",
    }

    def test_only_safe_text_files_are_indexed_and_secrets_are_redacted(self) -> None:
        report = build_index(self.root)
        self.assertEqual(report["indexed_files"], 2)
        paths = {r["path"] for r in search(self.root, "aardvark", limit=20, max_per_file=0)["results"]}
        self.assertEqual(paths, {"README.md", "src/config.py"})
        config_hit = search(self.root, "owner aardvark", limit=5)["results"]
        snippet = next(r["snippet"] for r in config_hit if r["path"] == "src/config.py")
        self.assertNotIn("sk-abcdefghijklmnopqrstuv", snippet)
        self.assertIn("[REDACTED]", snippet)
        self.assertEqual(search(self.root, "abcdefghijklmnopqrstuv")["results"], [])
        skipped = status(self.root)["skipped_files"]
        self.assertEqual(skipped.get("binary"), 1)
        self.assertEqual(skipped.get("too_large"), 1)


class FakeDenseEmbedder:
    """Deterministic concept embedder: synonyms share a dimension (test only)."""

    name = "fake-dense"
    kind = "dense"
    CONCEPTS = (
        {"car", "automobile", "vehicle", "sedan"},
        {"fruit", "apple", "banana", "orchard"},
        {"ledger", "journal", "bookkeeping"},
    )

    @property
    def dimensions(self) -> int:
        return len(self.CONCEPTS) + 1

    def signature(self) -> str:
        return "fake-dense/1"

    def embed(self, texts, *, is_query: bool = False):
        out = []
        for value in texts:
            words = set(value.lower().replace(".", " ").replace("/", " ").split())
            vec = [float(len(words & concept)) for concept in self.CONCEPTS] + [0.01]
            out.append(vec)
        return out


class DenseBackendTests(unittest.TestCase):
    def setUp(self) -> None:
        env = _clean_env()
        env.start()
        self.addCleanup(env.stop)
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-retrieval-dense-")
        self.addCleanup(self._tmp.cleanup)
        self.root = fx.make_repo(
            self._tmp.name,
            {
                "notes/garage.md": "# Garage\n\nThe sedan needs new tyres before winter.\n",
                "notes/kitchen.md": "# Kitchen\n\nBuy an apple and a banana tomorrow.\n",
                "notes/office.md": "# Office\n\nReconcile the journal at month end.\n",
            },
        )

    def test_dense_ranking_without_sqlite_vec_is_reported_degraded(self) -> None:
        with mock.patch.dict(os.environ, {vectors.DISABLE_SQLITE_VEC_ENV: "1"}):
            build_index(self.root, embedder=FakeDenseEmbedder())
            report = search(self.root, "automobile", embedder=FakeDenseEmbedder())
        self.assertEqual(report["results"][0]["path"], "notes/garage.md")  # no lexical overlap
        self.assertEqual(report["results"][0]["matched_by"], ["dense"])
        self.assertEqual(report["backend"]["retrieval_backend"], "hybrid-rrf(bm25 + fake-dense)")
        self.assertTrue(report["backend"]["vector_backend"].startswith("python-cosine (degraded"))
        self.assertTrue(report["backend"]["embedder"]["semantic"])

    def test_dense_index_without_embedder_falls_back_to_bm25_and_says_so(self) -> None:
        build_index(self.root, embedder=FakeDenseEmbedder())
        report = search(self.root, "banana")
        self.assertEqual(report["results"][0]["path"], "notes/kitchen.md")
        self.assertIn("degraded", report["backend"]["retrieval_backend"])
        self.assertTrue(any("dense ranking disabled" in note for note in report["notes"]))
        st = status(self.root)
        self.assertIn("degraded", st["retrieval_backend"])

    def test_changing_embedder_forces_full_rebuild(self) -> None:
        build_index(self.root, embedder=FakeDenseEmbedder())
        report = build_index(self.root, embedder=LexicalEmbedder())
        self.assertIn("embedder", report["rebuild_reason"])
        self.assertEqual(report["counts"]["indexed"], 3)
        self.assertEqual(status(self.root)["retrieval_backend"], "bm25-lexical")

    def test_python_cosine_matches_without_numpy(self) -> None:
        import sqlite3

        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("CREATE TABLE vectors (chunk_id INTEGER PRIMARY KEY, embedding BLOB NOT NULL)")
        data = {1: [1.0, 0.0, 0.0], 2: [0.6, 0.8, 0.0], 3: [0.0, 0.0, 1.0]}
        conn.executemany("INSERT INTO vectors VALUES (?, ?)", [(k, vectors.to_blob(v)) for k, v in data.items()])
        with_numpy = vectors.vector_search(conn, [1.0, 0.1, 0.0], 3, use_sqlite_vec=False)
        with mock.patch.dict(sys.modules, {"numpy": None}):
            without = vectors.vector_search(conn, [1.0, 0.1, 0.0], 3, use_sqlite_vec=False)
        self.assertEqual([c for c, _ in with_numpy], [1, 2, 3])
        self.assertEqual([c for c, _ in without], [1, 2, 3])
        for (_, a), (_, b) in zip(with_numpy, without):
            self.assertAlmostEqual(a, b, places=5)


class OptionalDependencyTests(unittest.TestCase):
    def test_modules_import_and_report_when_sqlite_vec_is_missing(self) -> None:
        """Product path: a fresh interpreter where ``import sqlite_vec`` fails."""
        code = "\n".join(
            [
                "import sys, sqlite3, json",
                "sys.modules['sqlite_vec'] = None",
                "import tools.cosmos_retrieval as r",
                "import tools.cosmos_retrieval.cli, tools.cosmos_mcp_server",
                "from tools.cosmos_retrieval import vectors",
                "conn = sqlite3.connect(':memory:')",
                "print(json.dumps(vectors.try_load_sqlite_vec(conn)))",
            ]
        )
        env = {k: v for k, v in os.environ.items() if k != vectors.DISABLE_SQLITE_VEC_ENV}
        proc = subprocess.run(
            [sys.executable, "-c", code], cwd=str(REPO_ROOT), env=env,
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ok, reason = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertFalse(ok)
        self.assertIn("not importable", reason)

    def test_auto_selection_without_model_is_lexical_and_explains_why(self) -> None:
        with _clean_env():
            embedder, selection = select_embedder("auto")
        self.assertEqual(embedder.kind, "lexical")
        self.assertIn("dense backend unavailable", selection["reason"])

    def test_explicit_onnx_request_fails_closed(self) -> None:
        with _clean_env(), tempfile.TemporaryDirectory() as empty:
            with self.assertRaises(RetrievalConfigError):
                select_embedder("onnx", model_dir=empty)
            with self.assertRaises(RetrievalConfigError):
                select_embedder("onnx", model_dir=Path(empty) / "absent")

    def test_lexical_embedder_refuses_to_pretend(self) -> None:
        with self.assertRaises(RetrievalConfigError):
            LexicalEmbedder().embed(["x"])


@unittest.skipUnless(
    importlib.util.find_spec("tokenizers") and importlib.util.find_spec("numpy"),
    "tokenizers/numpy not installed",
)
class OnnxEmbedderPoolingTests(unittest.TestCase):
    """Exercises the ONNX adapter with a real tokenizer and a stub session.

    No model is downloaded; this proves input feeding, attention-masked mean
    pooling and normalization, not the quality of any real model.
    """

    def _tokenizer(self):
        from tokenizers import Tokenizer, models, pre_tokenizers

        tok = Tokenizer(models.WordLevel({"[PAD]": 0, "[UNK]": 1, "hello": 2, "world": 3}, unk_token="[UNK]"))
        tok.pre_tokenizer = pre_tokenizers.Whitespace()
        return tok

    def test_mean_pooling_respects_attention_mask(self) -> None:
        import numpy as np

        seen: dict[str, object] = {}

        class Input:
            def __init__(self, name: str) -> None:
                self.name = name

        class Session:
            def get_inputs(self):
                return [Input("input_ids"), Input("attention_mask"), Input("token_type_ids")]

            def run(self, _outputs, feed):
                seen.update(feed)
                eye = np.eye(4, dtype=np.float32)
                return [eye[feed["input_ids"]]]  # (batch, seq, 4) one-hot per token id

        with tempfile.TemporaryDirectory() as model_dir:
            embedder = OnnxEmbedder(model_dir, session=Session(), tokenizer=self._tokenizer())
            vectors_out = embedder.embed(["hello", "hello world"])
        self.assertEqual(sorted(seen), ["attention_mask", "input_ids", "token_type_ids"])
        self.assertEqual(seen["input_ids"].tolist(), [[2, 0], [2, 3]])
        np.testing.assert_allclose(vectors_out[0], [0.0, 0.0, 1.0, 0.0], atol=1e-6)  # padding excluded
        np.testing.assert_allclose(vectors_out[1], [0.0, 0.0, 2 ** -0.5, 2 ** -0.5], atol=1e-6)
        self.assertEqual(embedder.dimensions, 4)
        self.assertEqual(embedder.kind, "dense")


class UnreadableIndexTests(_RepoTestCase):
    """LC1.22 honest-state hardening: an index SQLite cannot read (hot
    journal left by a killed build, truncated file, non-database file) must
    be reported precisely by ``status`` and must fail ``search``/``build``
    with an actionable ``RetrievalError`` — never a raw sqlite traceback
    and never a silent pass."""

    def _corrupt_index(self) -> Path:
        path = self.root / ".cosmos" / "retrieval" / "index.sqlite3"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not a sqlite database; simulates a killed/corrupt build " * 64)
        return path

    def test_status_reports_unreadable_index_honestly(self) -> None:
        self._corrupt_index()
        report = status(self.root)
        self.assertTrue(report["exists"])
        self.assertTrue(report["unreadable"])
        self.assertFalse(report["healthy"])
        self.assertTrue(report["stale"])
        self.assertIn("unreadable", report["retrieval_backend"])
        self.assertTrue(report["unreadable_reason"])
        self.assertIn("build", report["hint"])

    def test_status_cli_exits_2_and_renders_the_repair(self) -> None:
        from tools.cosmos_retrieval.cli import main as retrieval_main

        self._corrupt_index()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = retrieval_main(["status", "--root", str(self.root)])
        self.assertEqual(rc, 2)
        self.assertIn("UNREADABLE", out.getvalue())
        self.assertIn("repair", out.getvalue())

    def test_search_raises_clean_retrieval_error_not_sqlite_traceback(self) -> None:
        self._corrupt_index()
        with self.assertRaises(RetrievalError) as ctx:
            search(self.root, "anything")
        self.assertNotIsInstance(ctx.exception, sqlite3.Error)
        self.assertIn("unreadable", str(ctx.exception))
        self.assertIn("rebuild", str(ctx.exception))

    def test_build_on_unreadable_index_names_the_repair(self) -> None:
        self._corrupt_index()
        with self.assertRaises(RetrievalError) as ctx:
            build_index(self.root, embedder_preference="lexical")
        self.assertIn("unreadable", str(ctx.exception))
        self.assertIn("derived state", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
