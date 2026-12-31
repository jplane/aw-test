import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = (ROOT / ".github/workflows/factory-coding-worker.md").read_text()
LOCK = (ROOT / ".github/workflows/factory-coding-worker.lock.yml").read_text()
PROMPT = " ".join(SOURCE.split())


class WorkerIssueReferenceTests(unittest.TestCase):
    def test_only_fully_resolved_issues_get_closing_references(self):
        self.assertIn(
            "Use `Closes #N` only when this PR fully satisfies that issue's requirements.",
            PROMPT,
        )
        self.assertIn("- Fully resolved issue #101: `Closes #101`.", PROMPT)
        self.assertIn("auto-close-issue: false", SOURCE)
        self.assertIn('auto_close_issue\\":false', LOCK)

    def test_partial_or_research_work_stays_related(self):
        self.assertIn(
            "including partial implementation or research-only work.", PROMPT
        )
        self.assertIn(
            "- Partial or research-only work for issue #102: `Related to #102`.",
            PROMPT,
        )

    def test_security_issues_never_close_on_merge(self):
        self.assertIn(
            "for an issue labeled `security`, always use `Related to #N`, even "
            "for a complete fix.",
            PROMPT,
        )
        self.assertIn("Verification owns closure after merge.", PROMPT)

    def test_incidental_issue_mentions_are_not_relationships(self):
        self.assertIn(
            "Mentioning an issue in narrative text does not make it resolved or related.",
            PROMPT,
        )
        self.assertIn(
            "- An incidental narrative mention of issue #103: no relationship "
            "entry for #103.",
            PROMPT,
        )
        self.assertIn("never in the title or narrative", PROMPT)

    def test_negated_or_alternate_closing_phrases_are_forbidden(self):
        self.assertIn(
            "do not use negated or alternate closing-keyword phrases.", PROMPT
        )

    def test_multiple_issues_are_classified_independently(self):
        self.assertIn(
            "For multiple issues, list one relationship per issue and close only "
            "those explicitly resolved by this PR.",
            PROMPT,
        )
        self.assertIn(
            "- If #104 is resolved, #105 remains related, and #106 is incidental, "
            "list `Closes #104` and `Related to #105`; omit #106.",
            PROMPT,
        )
        self.assertNotIn("Refs #${{ github.event.issue.number }}", PROMPT)


if __name__ == "__main__":
    unittest.main()
