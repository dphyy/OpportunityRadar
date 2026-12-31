"""Fail in CI on malformed YAML and accidental expansion of pilot permissions."""

import unittest
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


class TelegramWorkflow(unittest.TestCase):
    def test_yaml_and_manual_scope(self):
        # BaseLoader keeps the GitHub key "on" a string under YAML 1.1.
        for file in WORKFLOWS.glob("*.yml"):
            with self.subTest(file=file.name):
                workflow = yaml.load(file.read_text(), Loader=yaml.BaseLoader)
                self.assertIn("jobs", workflow)
        source = (WORKFLOWS / "telegram-setup.yml").read_text()
        workflow = yaml.load(source, Loader=yaml.BaseLoader)
        self.assertEqual(set(workflow["on"]), {"workflow_dispatch"})
        inputs = workflow["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(set(inputs), {"action", "reset_confirmation"})
        self.assertNotIn("default", inputs["reset_confirmation"])
        self.assertEqual(inputs["action"]["default"], "check")
        self.assertEqual(
            inputs["action"]["options"], ["check", "start", "edit", "reset-profile"]
        )
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        job = workflow["jobs"]["onboarding"]
        self.assertEqual(
            job["if"],
            "github.event.repository.private == true && github.ref == 'refs/heads/main' && github.run_attempt == 1",
        )
        self.assertEqual(workflow["concurrency"]["cancel-in-progress"], "false")
        self.assertLessEqual(int(job["timeout-minutes"]), 65)
        for toggle in ("BOT_ENABLED", "DELIVERY_ENABLED", "FEEDBACK_ENABLED"):
            self.assertEqual(job["env"][toggle], "false")
        reset, check, listen = job["steps"][-3:]
        self.assertEqual(reset["if"], "inputs.action == 'reset-profile'")
        self.assertEqual(reset["run"], "python -m scripts.pilot_reset")
        self.assertEqual(reset["env"]["PILOT_ONBOARDING"], "${{ inputs.action }}")
        self.assertEqual(
            reset["env"]["PILOT_RESET_CONFIRMATION"],
            "${{ inputs.reset_confirmation }}",
        )
        self.assertNotIn("PILOT_ONBOARDING", check["env"])
        self.assertEqual(check["if"], "inputs.action == 'check'")
        self.assertEqual(
            listen["if"], "inputs.action == 'start' || inputs.action == 'edit'"
        )
        self.assertEqual(listen["env"]["PILOT_ONBOARDING"], "${{ inputs.action }}")
        for step in (reset, check, listen):
            for key in (
                "PILOT_BOT_USERNAME",
                "PILOT_PROJECT_REF",
                "PILOT_POOLER_HOST",
                "PILOT_DB_PASSWORD",
                "PILOT_TELEGRAM_BOT_TOKEN",
            ):
                self.assertEqual(step["env"][key], "${{ secrets." + key + " }}")
        self.assertEqual(source.count("secrets."), 15)
        self.assertNotIn("vars.", source)
        self.assertNotIn("upload-artifact", source)
