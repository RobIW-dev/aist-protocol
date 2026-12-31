import importlib.util
import unittest
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parent / "check-protocol-ratchet.py"
SPEC = importlib.util.spec_from_file_location("check_protocol_ratchet", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class ProtocolRatchetTests(unittest.TestCase):
    def test_detects_eval_new_function_and_bare_function(self) -> None:
        html = """
        <script>
          const a = eval("1+1");
          const b = new Function("return 2")();
          const c = Function("return 3")();
        </script>
        """
        counts = MOD.empty_counts()
        MOD.count_html_text(html, counts)
        self.assertEqual(counts["dynamicEval"], 3)

    def test_detects_document_write_js_url_and_todo(self) -> None:
        html = '<a href="javascript:void(0)">x</a><script>document.write("hi"); // TODO</script>'
        counts = MOD.empty_counts()
        MOD.count_html_text(html, counts)
        self.assertEqual(counts["documentWrite"], 1)
        self.assertEqual(counts["javascriptUrl"], 1)
        self.assertEqual(counts["todoMarkers"], 1)

    def test_aist_header_validation(self) -> None:
        valid = "@AIST/5.0\n§HEADER\nproject: x\n§ESSENCE\nsummary\n"
        invalid = "missing header\n"
        self.assertEqual(MOD.check_aist_text(valid), 0)
        self.assertEqual(MOD.check_aist_text(invalid), 1)


if __name__ == "__main__":
    unittest.main()
