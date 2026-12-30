"""The Compose service of the optional local embedding model (ADR-043): off by default, no download, no secrets."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = ROOT / "apps" / "backend" / "Dockerfile"


def service(name: str, file: str) -> str:
    """The block of a service, without comments."""
    text = (ROOT / file).read_text(encoding="utf-8")
    text = re.sub(r"(?m)^\s*#.*\n", "", text)
    match = re.search(rf"(?ms)^  {name}:\n(.*?)(?=^  \S|^\S)", text)
    assert match is not None, f"{file}: no service {name}"
    return match.group(1)


class LocalEmbeddingsTests(unittest.TestCase):
    def test_the_service_starts_only_with_its_profile(self) -> None:
        for file in ("compose.yaml", "compose.prod.yaml"):
            with self.subTest(file=file):
                self.assertIn("profiles: [local-embeddings]", service("embedding-service", file))
                for other in ("backend", "worker"):
                    self.assertNotIn("embedding-service:\n", service(other, file))  # no depends_on

    def test_the_service_gets_no_secrets_and_cannot_change_the_model(self) -> None:
        for file in ("compose.yaml", "compose.prod.yaml"):
            with self.subTest(file=file):
                block = service("embedding-service", file)
                self.assertIn("- embedding-models:/var/lib/plummy/models:ro", block)
                for forbidden in ("ports:", "secrets", "DATABASE_URL", "REDIS_URL", "storage-data", "*api-env"):
                    self.assertNotIn(forbidden, block)
                self.assertIn("mem_limit:", block)

    def test_production_allows_exactly_the_address_of_the_service(self) -> None:
        text = (ROOT / "compose.prod.yaml").read_text(encoding="utf-8")
        address = re.search(r"ipv4_address: (\S+)", service("embedding-service", "compose.prod.yaml"))
        assert address is not None
        self.assertIn(f"EMBEDDING_SERVICE_CIDR: {address.group(1)}/32", text)
        self.assertRegex(text, r"(?m)^  embeddings:\n    internal: true$")

    def test_no_image_or_start_command_fetches_the_model(self) -> None:
        self.assertNotRegex(DOCKERFILE.read_text(encoding="utf-8"), r"(?i)bge-m3/resolve|snapshot_download.*bge")
        for file in ("compose.yaml", "compose.prod.yaml"):
            self.assertNotIn("huggingface.co", (ROOT / file).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
