"""Unit tests for Cosmos Deployment Topology Reconciler (Phase DEF-4, GCCM Layer 4)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.cosmos_deployment_reconciler import (
    BLOCKED_CONTRADICTION,
    CONTRADICTION_CODE,
    MISSING_TOPOLOGY,
    NO_OUTPUT,
    VERIFIED,
    DeploymentVerdict,
    extract_primary_url,
    extract_urls,
    get_canonical_domain,
    hostname_of,
    is_cloud_provider_default_origin,
    load_topology_spec,
    reconcile_deployment_output,
    urls_equivalent,
)


class ReconcilerTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, rel: str, content: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path


class UrlExtractionTests(ReconcilerTestBase):
    def test_extract_urls_dedupes_and_preserves_order(self) -> None:
        output = ("Deployed to https://my-worker.sub.workers.dev\n"
                  "Preview https://my-worker.sub.workers.dev and https://app.example.com")
        self.assertEqual(extract_urls(output),
                         ["https://my-worker.sub.workers.dev", "https://app.example.com"])

    def test_extract_urls_handles_trailing_punctuation(self) -> None:
        self.assertEqual(extract_urls("See https://app.example.com."), ["https://app.example.com"])
        self.assertEqual(extract_urls("(https://app.example.com)"), ["https://app.example.com"])

    def test_extract_primary_url_returns_first(self) -> None:
        self.assertEqual(extract_primary_url("first https://a.example.com then https://b.example.com"),
                         "https://a.example.com")

    def test_no_url_returns_none(self) -> None:
        self.assertIsNone(extract_primary_url("No deployment URL here"))
        self.assertIsNone(extract_primary_url(""))

    def test_hostname_of_strips_scheme_path_port(self) -> None:
        self.assertEqual(hostname_of("https://app.example.com/path?q=1"), "app.example.com")
        self.assertEqual(hostname_of("http://APP.Example.COM:8080/"), "app.example.com")
        # Scheme-less bare hosts are accepted.
        self.assertEqual(hostname_of("app.example.com"), "app.example.com")
        # Reject clearly-invalid input.
        self.assertIsNone(hostname_of("../etc/passwd"))
        self.assertIsNone(hostname_of(""))

    def test_urls_equivalent_compare_hosts(self) -> None:
        self.assertTrue(urls_equivalent("https://app.example.com/v1", "http://app.example.com"))
        self.assertTrue(urls_equivalent("https://APP.EXAMPLE.com", "https://app.example.com"))
        self.assertFalse(urls_equivalent("https://a.example.com", "https://b.example.com"))


class ProviderOriginDetectionTests(ReconcilerTestBase):
    def test_cloudflare_workers_dev_detected(self) -> None:
        self.assertTrue(is_cloud_provider_default_origin("https://my-worker.subdomain.workers.dev"))
        self.assertTrue(is_cloud_provider_default_origin("https://pub.pages.dev/index.html"))

    def test_various_provider_defaults_detected(self) -> None:
        for url in (
            "https://my-app.netlify.app", "https://my-app.vercel.app",
            "https://my-app.firebaseapp.com", "https://my-app.web.app",
            "https://my-app.azurewebsites.net", "https://d111111abcdef8.cloudfront.net",
            "https://my-app.herokuapp.com", "https://my-app.fly.dev",
        ):
            with self.subTest(url=url):
                self.assertTrue(is_cloud_provider_default_origin(url), f"expected {url} detected")

    def test_s3_website_endpoint_detected(self) -> None:
        self.assertTrue(is_cloud_provider_default_origin(
            "http://my-bucket.s3-website-us-east-1.amazonaws.com"))

    def test_custom_domain_not_flagged(self) -> None:
        self.assertFalse(is_cloud_provider_default_origin("https://app.example.com"))
        self.assertFalse(is_cloud_provider_default_origin("https://api.mycompany.io"))
        self.assertFalse(is_cloud_provider_default_origin("https://workers.mycompany.com"))

    def test_non_url_returns_false(self) -> None:
        self.assertFalse(is_cloud_provider_default_origin("not-a-url"))
        self.assertFalse(is_cloud_provider_default_origin(""))


class TopologyPrecedenceTests(ReconcilerTestBase):
    def test_json_spec_wins_over_markdown(self) -> None:
        self.write(".cosmos/specs/deployment-topology.json",
                   '{"canonical_domain": "json.example.com"}')
        self.write("docs/TOPOLOGY.md", "canonical_domain: md.example.com\n")
        self.assertEqual(load_topology_spec(self.root)["canonical_domain"], "json.example.com")

    def test_markdown_topology_parsed(self) -> None:
        self.write("TOPOLOGY.md",
                   "# Deployment Topology\ncanonical_domain: app.example.com\nenvironment: production\n")
        spec = load_topology_spec(self.root)
        self.assertEqual(spec["canonical_domain"], "app.example.com")
        self.assertEqual(spec["environment"], "production")

    def test_governed_graph_node_used_when_no_file(self) -> None:
        records = [
            {"id": "n1", "node_type": "deployment.topology", "display_name": "graph.example.com"},
            {"id": "n2", "node_type": "artifact", "display_name": "worker.js"},
        ]
        self.write(".cosmos/graph.json", json.dumps(records))
        self.assertEqual(load_topology_spec(self.root)["canonical_domain"], "graph.example.com")

    def test_wangler_route_used_as_fallback(self) -> None:
        self.write("wrangler.toml",
                   'name = "my-worker"\naccount_id = "abc123"\nroute = "https://wrangler.example.com/*"\n')
        self.assertEqual(load_topology_spec(self.root)["canonical_domain"], "https://wrangler.example.com/*")

    def test_no_topology_returns_none(self) -> None:
        self.assertIsNone(load_topology_spec(self.root))
        self.assertIsNone(get_canonical_domain(self.root))

    def test_get_canonical_domain_convenience(self) -> None:
        self.write("TOPOLOGY.md", "canonical_domain: conv.example.com\n")
        self.assertEqual(get_canonical_domain(self.root), "conv.example.com")


class ReconciliationVerdictTests(ReconcilerTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.write("TOPOLOGY.md", "canonical_domain: app.example.com\n")

    def test_matching_url_verified(self) -> None:
        verdict = reconcile_deployment_output(
            "Deployment complete. Live at https://app.example.com/v1", self.root)
        self.assertEqual(verdict.status, VERIFIED)
        self.assertEqual(verdict.canonical_url, "app.example.com")
        self.assertFalse(verdict.suppressed)

    def test_workers_dev_origin_blocked_with_incident(self) -> None:
        """Google Antigravity scenario: CLI emits .workers.dev while a canonical
        custom domain is governed. Must be BLOCKED, suppressed, recorded."""
        verdict = reconcile_deployment_output(
            "Uploaded my-worker (3.38 sec)\nPublished my-worker (1.80 sec)\n"
            "  https://my-worker.123abc.workers.dev\n  Current Deployment ID: dpl_abc123", self.root)
        self.assertEqual(verdict.status, BLOCKED_CONTRADICTION)
        self.assertEqual(verdict.canonical_url, "app.example.com")
        self.assertEqual(verdict.observed_url, "https://my-worker.123abc.workers.dev")
        self.assertEqual(verdict.violation_code, CONTRADICTION_CODE)
        self.assertTrue(verdict.suppressed)
        self.assertIsNotNone(verdict.incident_id)
        incidents_dir = self.root / ".cosmos" / "evidence" / "incidents"
        self.assertTrue(any(incidents_dir.glob("incident-deploy-*.json")))
        record = json.loads(
            (incidents_dir / f"{verdict.incident_id.replace(':', '-')}.json").read_text())
        self.assertEqual(record["severity"], "HIGH")
        self.assertEqual(record["code"], CONTRADICTION_CODE)
        self.assertEqual(record["observed_url"], "https://my-worker.123abc.workers.dev")
        self.assertEqual(record["expected_canonical_domain"], "app.example.com")
        self.assertTrue(record["digest"].startswith("sha256:"))

    def test_verdict_to_dict_omits_none(self) -> None:
        verdict = DeploymentVerdict(
            schema="x", status=NO_OUTPUT, canonical_url=None, observed_url=None, message="none")
        d = verdict.to_dict()
        self.assertNotIn("canonical_url", d)
        self.assertNotIn("violation_code", d)


class ReconciliationEdgeCaseTests(ReconcilerTestBase):
    def test_no_url_in_output(self) -> None:
        verdict = reconcile_deployment_output("Deployment successful (no URL emitted)", self.root)
        self.assertEqual(verdict.status, NO_OUTPUT)
        self.assertFalse(verdict.suppressed)

    def test_no_governed_topology(self) -> None:
        verdict = reconcile_deployment_output("https://app.example.com", self.root)
        self.assertEqual(verdict.status, MISSING_TOPOLOGY)
        self.assertTrue(verdict.suppressed)

    def test_review_mismatch_for_unknown_origin(self) -> None:
        self.write("TOPOLOGY.md", "canonical_domain: app.example.com\n")
        verdict = reconcile_deployment_output("https://totally-custom.example.org", self.root)
        self.assertEqual(verdict.status, "REVIEW_MISMATCH")
        self.assertTrue(verdict.suppressed)
        self.assertIsNone(verdict.incident_id)

    def test_provider_default_blocked_across_providers(self) -> None:
        self.write("TOPOLOGY.md", "canonical_domain: app.example.com\n")
        for url in ("https://my-app.netlify.app", "https://my-app.vercel.app",
                    "https://my-app.herokuapp.com", "https://my-app.fly.dev"):
            with self.subTest(url=url):
                verdict = reconcile_deployment_output(url, self.root)
                self.assertEqual(verdict.status, BLOCKED_CONTRADICTION, f"{url} should be blocked")
                self.assertTrue(verdict.suppressed)
                self.assertIsNotNone(verdict.incident_id)


if __name__ == "__main__":
    unittest.main()
