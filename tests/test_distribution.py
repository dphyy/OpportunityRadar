"""The public repository can run synthetic checks without a deployment."""

from pathlib import Path
import json
import re
import unittest

import yaml
from oppbot.profile import Profile


ROOT = Path(__file__).resolve().parents[1]
ACTIVE = ROOT / ".github/workflows"
TEMPLATES = ROOT / "docs/workflows"
PRIVATE = "github.event.repository.private == true && github.ref == 'refs/heads/main'"


def workflow(path):
    return yaml.load(path.read_text(), Loader=yaml.BaseLoader)


class DistributionTests(unittest.TestCase):
    def test_guides_link_to_available_files_and_headings(self):
        guides = [
            ROOT / "README.md",
            *(ROOT / "docs").glob("*.md"),
            *(ROOT / ".github").glob("*.md"),
        ]
        for guide in guides:
            doc = guide.read_text()
            links = re.findall(r"\[[^\]]*\]\(([^)]+)\)", doc) + re.findall(
                r'<img [^>]*src="([^"]+)"', doc
            )
            for link in links:
                if link.startswith("https://"):
                    continue
                with self.subTest(guide=guide.name, link=link):
                    path, _, anchor = link.partition("#")
                    target = (guide.parent / path).resolve() if path else guide
                    self.assertTrue(target.is_relative_to(ROOT))
                    self.assertTrue(target.exists())
                    if anchor:
                        headings = re.findall(r"^#+ (.+)$", target.read_text(), re.M)
                        self.assertIn(
                            anchor,
                            [
                                re.sub(r"[^\w -]", "", heading.lower()).replace(
                                    " ", "-"
                                )
                                for heading in headings
                            ],
                        )

    def test_profile_example_can_be_loaded(self):
        guide = (ROOT / "docs/configuration.md").read_text()
        (example,) = re.findall(r"\x60{3}json\n(.*?)\n\x60{3}", guide, re.S)
        profile = Profile.parse(json.loads(example))
        self.assertEqual(profile.countries, ("Singapore",))
        self.assertTrue(profile.full_time_jobs_only)

    def test_guided_install_requires_an_explicit_action_and_successful_preparation(
        self,
    ):
        setup = workflow(ACTIVE / "pilot-setup.yml")
        action = setup["on"]["workflow_dispatch"]["inputs"]["action"]
        self.assertEqual(action["default"], "verify")
        self.assertIn("install", action["options"])
        prepare, listen = setup["jobs"]["verify"]["steps"][-2:]
        self.assertEqual(prepare["run"], "python -m scripts.pilot_setup")
        self.assertEqual(
            prepare["env"]["PILOT_ACTION"],
            "${{ inputs.action == 'install' && 'prepare' || inputs.action }}",
        )
        self.assertEqual(listen["if"], "success() && inputs.action == 'install'")
        self.assertNotIn("PILOT_CHAT_CODE", listen["env"])
        self.assertEqual(listen["env"]["PILOT_ONBOARDING"], "start")
        self.assertEqual(listen["run"], "python -u -m scripts.telegram_onboarding")
        for flag in ("BOT_ENABLED", "FEEDBACK_ENABLED", "DELIVERY_ENABLED"):
            self.assertEqual(listen["env"][flag], "false")

    def test_public_jobs_are_synthetic_and_pilots_are_private(self):
        for path in ACTIVE.glob("*.y*ml"):
            with self.subTest(file=path.name):
                data = workflow(path)
                triggers = set(data["on"])
                if path.name in ("model.yml", "test.yml"):
                    self.assertFalse(
                        triggers - {"push", "pull_request", "workflow_dispatch"}
                    )
                    self.assertNotIn("secrets.", path.read_text())
                    continue
                if path.name in ("opportunities.yml", "learning.yml"):
                    # Self-hosters can install the guarded templates in their copy.
                    self.assertEqual(
                        data, workflow(TEMPLATES / (path.name + ".example"))
                    )
                    continue
                self.assertEqual(triggers, {"workflow_dispatch"})
                inputs = data["on"]["workflow_dispatch"]["inputs"]
                self.assertFalse(
                    {"bot_username", "project_ref", "pooler_host"} & set(inputs)
                )
                for job in data["jobs"].values():
                    self.assertIn(
                        job["if"], (PRIVATE, PRIVATE + " && github.run_attempt == 1")
                    )
                for key in (
                    "PILOT_PROJECT_REF",
                    "PILOT_POOLER_HOST",
                    "PILOT_BOT_USERNAME",
                ):
                    for value in re.findall(
                        r"(?m)^\s*" + key + r": (.+)$", path.read_text()
                    ):
                        self.assertEqual(value, "${{ secrets." + key + " }}")

    def test_templates_require_private_main_and_scheduled_opt_in(self):
        for path in TEMPLATES.glob("*.example"):
            for job in workflow(path)["jobs"].values():
                self.assertTrue(job["if"].startswith(PRIVATE + " && ("))
                self.assertIn("vars.BOT_ENABLED == 'true'", job["if"])

    def test_github_actions_are_pinned_with_limited_permissions(self):
        for path in [*ACTIVE.glob("*.y*ml"), *TEMPLATES.glob("*.example")]:
            with self.subTest(file=path.name):
                data = workflow(path)
                self.assertEqual(data["permissions"], {"contents": "read"})
                for job in data["jobs"].values():
                    self.assertNotIn("permissions", job)
                    for step in job["steps"]:
                        if "uses" not in step:
                            continue
                        self.assertRegex(
                            step["uses"], r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$"
                        )
                        if step["uses"].startswith("actions/checkout@"):
                            self.assertEqual(
                                step["with"]["persist-credentials"], "false"
                            )
