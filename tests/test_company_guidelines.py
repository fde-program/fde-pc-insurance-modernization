from __future__ import annotations

import re

from app.config import FIXTURES_DIR

GUIDELINES = FIXTURES_DIR / "company_guidelines"
POLICIES = FIXTURES_DIR / "policy_documents"
LINES = (
    "Document",
    "Document type",
    "In force",
    "Step of the claim",
    "Kind of claim",
    "Owner",
    "Who may read it",
    "Policy number",
)


def documents():
    return sorted(GUIDELINES.rglob("JVM-*.md"))


def top_lines(path):
    text = path.read_text(encoding="utf-8")
    return dict(re.findall(r"^- \*\*(.+?):\*\* (.+)$", text, re.M))


def test_the_library_is_here():
    assert len(list(GUIDELINES.glob("JVM-*.md"))) == 46


def test_each_document_carries_its_own_details():
    for path in documents():
        found = top_lines(path)
        assert not [name for name in LINES if not found.get(name)], path.name
        assert path.stem.startswith(found["Document"]), path.name
        assert found["Policy number"].startswith("None"), path.name
        assert "Synthetic training document" in path.read_text(encoding="utf-8"), path.name


def test_a_guideline_never_sits_among_the_customers_policies():
    assert not list(POLICIES.rglob("JVM-GUIDE-*")) + list(POLICIES.rglob("JVM-BUL-*"))
    assert not list(GUIDELINES.rglob("JVM-DOC-*"))
