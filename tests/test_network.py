"""Run with: python -m unittest discover tests"""
import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

from agentnet.agents import Member
from agentnet.attacks import run_attack
from agentnet.brain import ModelBrain, RuleBrain
from agentnet.dashboard import Control, make_server
from agentnet.identity import seal
from agentnet.network import Refused, WorkFailed
from agentnet.scenario import build_world
from agentnet.studyguide import item_problems, judge_check, judge_guide


class Teamwork(unittest.TestCase):
    def test_three_agents_finish_a_guide_for_many_seeds(self):
        for seed in range(30):
            world = build_world(seed)
            guide = world.request_guide()
            self.assertEqual(judge_guide(guide.task, guide.result), [])
            self.assertEqual(len({c.worker for c in world.network.contracts.values()}), 3)
            self.assertTrue(all(world.score(n) > 50 for n in ("Quill", "Scholar", "Sentinel")))

    def test_crashed_agent_is_replaced(self):
        world = build_world(1)
        world.members["Quill"].brain = Broken()
        self.assertIsNone(world.request_guide())
        self.assertLess(world.score("Quill"), 50)


class Broken(RuleBrain):
    def write_items(self, topic, claims):
        raise WorkFailed("model is down")


class Rules(unittest.TestCase):
    SENTENCES = ["Plants use 6 molecules of water to make sugar."]

    def item(self, **changes):
        return {"source": 0, "explanation": self.SENTENCES[0], "question": "What do plants make?", "answer": "sugar", **changes}

    def test_item_faults(self):
        self.assertEqual(item_problems(self.item(), self.SENTENCES), [])
        for bad in ({"source": 9}, {"source": -1}, {"answer": "gold"}, {"answer": ""}, {"question": "Is it sugar?"},
                    {"question": " "}, {"explanation": "Plants use 60 molecules of water."}, {"explanation": "Cats sleep."}):
            self.assertTrue(item_problems(self.item(**bad), self.SENTENCES), bad)

    def test_checker_cannot_wave_faults_through(self):
        task = {"material": self.SENTENCES[0], "items": [self.item(answer="gold")]}
        self.assertTrue(judge_check(task, {"findings": [{"item": 0, "ok": True, "reason": ""}]}))
        self.assertTrue(judge_check(task, {"findings": []}))


class Trust(unittest.TestCase):
    def test_rejoining_under_the_same_owner_does_not_wipe_the_record(self):
        world, _ = run_attack("impersonation")
        world.add("Fresh", "Shady Co", Member(world.network), ("research",), ("deliver",))
        self.assertLess(world.score("Fresh"), 50)

    def test_permissions_are_enforced(self):
        world = build_world()
        with self.assertRaises(Refused):
            world.members["Scholar"].send("hire", skill="research", task={})

    def test_outsider_cannot_hang_a_job_under_a_human_request(self):
        world = build_world()
        world.request_guide()
        outsider = world.add("Outsider", "Other", Member(world.network), (), ("hire",))
        with self.assertRaises(Refused):
            outsider.send("hire", skill="research", task={}, parent="C1")

    def test_malformed_work_is_rejected_not_crashed(self):
        world = build_world()
        for result in (None, {}, {"claims": 3}, {"claims": [{"source": "x"}]}):
            contract = world.members["Maya"].send("hire", skill="research", task={"material": "A b.", "topic": "t", "count": 1})
            worker = next(m for m in world.members.values() if m.id == contract.worker)
            worker.send("deliver", contract=contract.id, result=result)
            self.assertEqual(contract.status, "rejected")

    def test_log_notices_edits(self):
        world = build_world()
        world.request_guide()
        self.assertTrue(world.network.ledger.intact())
        world.network.ledger.entries[10]["why"] = "nothing to see here"
        self.assertFalse(world.network.ledger.intact())


class Attacks(unittest.TestCase):
    def test_impersonation_is_blocked_and_victim_unharmed(self):
        for seed in range(10):
            _, report = run_attack("impersonation", seed)
            self.assertTrue(all(step.blocked for step in report.steps))
            self.assertLess(report.after, report.before)
            self.assertIn("stayed", report.notes[0])

    def test_fake_reviews_gain_nothing(self):
        for seed in range(10):
            world, report = run_attack("fake-reviews", seed)
            self.assertIn("by 0.0", report.notes[0])
            self.assertTrue(world.network.trust.quarantined(world.members["Booster"].id))

    def test_bad_work_is_rejected_but_lazy_work_is_not(self):
        for seed in range(10):
            world, report = run_attack("bad-work", seed)
            self.assertTrue(all(step.blocked for step in report.steps[:-1]))
            self.assertFalse(report.steps[-1].blocked)
            self.assertLessEqual(report.after, 25)
            self.assertIn("All", report.notes[0])


class HumanControl(unittest.TestCase):
    def test_stopping_everything_mid_job(self):
        world = build_world(1)
        world.network.listeners.append(lambda e: e.action == "deliver" and world.network.stop())
        with self.assertRaises(Refused):
            world.request_guide()
        self.assertFalse([c for c in world.network.contracts.values() if c.status in ("open", "accepted")])
        self.assertEqual(world.score("Scholar"), 50)
        world.network.listeners.clear()
        world.network.resume()
        self.assertIsNotNone(world.request_guide())

    def test_stopping_the_lead_mid_job_is_blameless(self):
        world = build_world(1)
        quill = world.members["Quill"]
        world.network.listeners.append(
            lambda e: e.action == "deliver" and e.sender != quill.id and world.network.stop(quill.id))
        self.assertIsNone(world.request_guide())
        self.assertEqual(world.score("Quill"), 50)

    def test_stopped_agent_cannot_act(self):
        world = build_world()
        quill = world.members["Quill"]
        world.network.stop(quill.id)
        with self.assertRaises(Refused):
            world.network.submit(seal(quill.keys, "hire", {"skill": "research", "task": {}}))


class Dashboard(unittest.TestCase):
    def setUp(self):
        self.control = Control()
        self.control.world.network.pace = 0.05
        self.server = make_server(0, self.control)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def post(self, path, headers=None, **body):
        request = urllib.request.Request(self.url + path, json.dumps(body).encode(), headers or {"X-Agentnet": "1"})
        return urllib.request.urlopen(request).status

    def test_guide_stop_and_cross_site_protection(self):
        self.assertEqual(self.post("/api/guide"), 200)
        self.assertEqual(self.post("/api/stop"), 200)
        while self.control.busy:
            time.sleep(0.02)
        self.assertIn("Stopped", self.control.output)
        for headers in ({"X-Other": "1"}, {"X-Agentnet": "1", "Host": "evil.example"}):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.post("/api/resume", headers)
            self.assertEqual(caught.exception.code, 403)


class ModelConnection(unittest.TestCase):
    """Uses a pretend model server. This checks the wiring, not a real model's quality."""

    def serve(self, answer):
        class Fake(BaseHTTPRequestHandler):
            def do_POST(self):
                messages = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"]
                content = answer(messages[0]["content"], json.loads(messages[1]["content"]))
                body = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return ModelBrain("fake", f"http://127.0.0.1:{server.server_port}")

    def test_faulty_model_draft_is_caught_and_fixed(self):
        def answer(system, data):
            if "Choose the" in system:
                return '```json\n{"sentences": [0, 1, 2, 3, 4, 5]}\n```'
            if "For each claim" in system:
                return json.dumps({"items": [
                    {"source": c["source"], "explanation": "Invented 99 things.", "question": "?", "answer": "gold"}
                    for c in data["claims"]]})
            return '{"faults": [{"item": 0, "reason": "unsupported"}]}'

        world = build_world(3, self.serve(answer))
        guide = world.request_guide()
        self.assertEqual(judge_guide(guide.task, guide.result), [])

    def test_model_that_leaves_things_out_is_asked_again(self):
        def answer(system, data):
            if "Choose the" in system:
                return json.dumps({"sentences": list(data["sentences"])[:4]})
            return json.dumps({"items": [
                {"source": c["source"], "explanation": c["text"], "question": "?", "answer": "x"}
                for c in data["claims"][:4]]})

        brain = self.serve(answer)
        self.assertEqual(brain.pick_facts("t", list("abcdefgh"), 6), [0, 1, 2, 3, 4, 5])
        claims = [{"source": n, "text": "a"} for n in range(6)]
        self.assertEqual([i["source"] for i in brain.write_items("t", claims)], [0, 1, 2, 3, 4, 5])

    def test_nonsense_reply_fails_cleanly(self):
        world = build_world(3, self.serve(lambda system, data: "I am a teapot"))
        self.assertIsNone(world.request_guide())


if __name__ == "__main__":
    unittest.main()
