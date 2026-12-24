#!/usr/bin/env python3
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TRACE = Path(__file__).resolve().parent / "trace.py"
REQUIREMENT = "| REQ-WEB-012 | Shared state is linearizable. | Proof | v1 |\n"


# @req REQ-PROC-007, REQ-PROC-008
class StrictTraceability(unittest.TestCase):
    def passes(self, name, source):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for folder in ("docs", "tools/ci", "specs"):
                (root / folder).mkdir(parents=True)
            shutil.copy(TRACE, root / "tools" / "ci")
            (root / "docs" / "requirements.md").write_text(REQUIREMENT, encoding="utf-8")
            (root / "specs" / name).write_text(source, encoding="utf-8")
            command = [sys.executable, "-I", str(root / "tools" / "ci" / "trace.py"), "--strict"]
            environment = {name: value for name, value in os.environ.items() if name != "GITHUB_STEP_SUMMARY"}
            result = subprocess.run(command, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return result.returncode == 0

    def test_a_citation_covers_a_requirement(self):
        self.assertTrue(self.passes("Lib.antt", "-- @req REQ-WEB-012\n"))
        self.assertTrue(self.passes("lib.rt", "    /// @req REQ-WEB-012 , REQ-WEB-012\n"))

    def test_other_text_is_no_tag(self):
        for line in [
            'let path = b"/@request";',
            'let text = b"@req-part REQ-WEB-012";',
            'let text = b"\n// @req-part REQ-WEB-012\n";',
            'let text = r#""\n// @req-part REQ-WEB-012\n"#;',
            "let quote = b'\"'; let more = b'\"';",
            "// Write to user@required.test, or see /@requests for details.",
            "value @ REQUEST_MIN..=REQUEST_MAX => value,",
        ]:
            self.assertTrue(self.passes("lib.rt", "// @req REQ-WEB-012\n" + line + "\n"), line)

    def test_only_a_tag_covers_a_requirement(self):
        for source in [
            "",
            'fn probe() { let _ = b"@req REQ-WEB-012"; }\n',
            'let text = b"\n// @req REQ-WEB-012\n";\n',
            'let text = b"\\"\n// @req REQ-WEB-012\n";\n',
            'let text = r#""\n// @req REQ-WEB-012\n"#;\n',
            "// REQ-WEB-012\n",
        ]:
            self.assertFalse(self.passes("lib.rt", source), source)

    def test_a_part_does_not_cover_a_requirement(self):
        self.assertFalse(self.passes("lib.rt", "// @req REQ-WEB-012\n// @req-part REQ-WEB-012\n"))

    def test_misspelled_tags_fail(self):
        for line in [
            "// @req-part REQ-WEB-12",
            "// @req-part REQ-WEB-0123",
            "// @req-part REQ-WEB-012, REQ-X",
            "// @req-part",
            "// @req-parts REQ-WEB-012",
            "// @Req-part REQ-WEB-012",
            "// @ req-part REQ-WEB-012",
            "// @rq REQ-WEB-012",
            "// @req REQ-WEB-012 in part",
            "// @req REQ-WEB-999",
            "fn probe() {} // @req-part REQ-WEB-12",
        ]:
            self.assertFalse(self.passes("lib.rt", "// @req REQ-WEB-012\n" + line + "\n"), line)


if __name__ == "__main__":
    unittest.main()
