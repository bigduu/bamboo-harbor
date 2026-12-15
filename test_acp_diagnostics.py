"""Offline tests of the ACP diagnostic boundary."""

import json
from pathlib import Path
import tempfile
import unittest

from examples.acp_diagnostics import collect


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.agent = self.work / "tb41" / "example" / "agent"
        self.agent.mkdir(parents=True)
        self.summary = self.agent / "acp-summary.json"

    def test_scored_error_not_lost(self):
        trial = {
            "reward_valid": True,
            "exception_info": {"exception_type": "NonZeroAgentExitCodeError",
                               "exception_message": "Command failed (exit 1): --instruction=SECRET timeout"},
            "agent_result": {"metadata": {"acp": {
                "initialize": {}, "requested_model": "SECRET", "resolved_session_model_id": "SECRET",
                "error": {"type": "RequestError", "message": "Internal error SECRET"},
            }}},
        }
        (self.agent / "acp.txt").write_text("SECRET connection reset")
        run = self.agent / "bamboo" / "session" / "turn" / "run.json"
        run.parent.mkdir(parents=True)
        run.write_text(json.dumps({"status": "error", "settings": {"workspace": "SECRET"}}))
        record = collect(self.work, trial)
        self.assertEqual(record["runner_exit"], 1)
        self.assertIsNone(record["possible_signal"])
        self.assertTrue(record["model_matched"])
        self.assertEqual(record["bamboo_status"], "error")
        self.assertEqual(record["acp_error"]["type"], "RequestError")
        self.assertEqual(record["acp_error"]["hints"], ["internal_error"])
        self.assertEqual(record["startup_hints"], [])
        self.assertNotIn("SECRET", json.dumps(record))

    def test_summary_without_trial_and_private_fields(self):
        self.summary.write_text(json.dumps({
            "initialize": {}, "session": {"SECRET": True}, "instruction": "SECRET",
            "set_model_error": {"message": "Invalid params SECRET", "code": -32602,
                                "data": {"detail": "Bearer SECRET"}},
            "error": {"type": "SECRET", "message": "SECRET"},
            "prompt_response": {"stopReason": "end_turn", "SECRET": 42},
        }))
        record = collect(self.work, {})
        self.assertTrue(record["session_created"])
        self.assertEqual(record["model_error"]["rpc_code"], -32602)
        self.assertEqual(record["model_error"]["hints"], ["invalid_params"])
        self.assertEqual(record["acp_error"]["type"], "other")
        self.assertEqual(record["stop_reason"], "end_turn")
        self.assertNotIn("SECRET", json.dumps(record))

    def test_malformed_summary_and_early_launcher_exit(self):
        self.summary.write_text("{")
        (self.agent / "acp.txt").write_text("SECRET Bamboo release SHA-256 mismatch")
        details = {"exception_type": "SECRET", "exception_message": "Command failed (exit 137): SECRET"}
        record = collect(self.work, {"exception_info": details})
        self.assertFalse(record["summary_present"])
        self.assertEqual(record["possible_signal"], "SIGKILL")
        self.assertEqual(record["startup_hints"], ["release_checksum"])
        self.assertNotIn("SECRET", json.dumps(record))

    def test_links_and_ambiguous_trials_ignored(self):
        private = self.work / "private"
        private.write_text('{"initialize":{}}')
        self.summary.symlink_to(private)
        self.assertFalse(collect(self.work, {})["initialized"])
        self.summary.unlink()
        self.summary.write_bytes(private.read_bytes())
        other = self.work / "tb41" / "other" / "agent"
        other.mkdir(parents=True)
        (other / self.summary.name).write_bytes(private.read_bytes())
        self.assertFalse(collect(self.work, {})["initialized"])


if __name__ == "__main__":
    unittest.main()
