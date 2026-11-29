import json
import os
import shutil
import tempfile
import unittest

from navigator.recorder import StepTransition, TrajectoryRecorder


class TestTrajectoryRecorder(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.recorder = TrajectoryRecorder(output_dir=self.test_dir)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_record_step_and_save_trajectory(self):
        traj_id = self.recorder.start_trajectory(
            goal="Encontrar definicion de Red Neuronal", start_url="https://es.wikipedia.org/wiki/IA"
        )
        self.assertIsNotNone(traj_id)

        # Step 1
        transition1 = StepTransition(
            step_index=0,
            url="https://es.wikipedia.org/wiki/IA",
            dom_elements=[
                {"id": "e1", "tag": "a", "text": "Red neuronal", "role": "link"},
                {"id": "e2", "tag": "input", "text": "", "role": "searchbox"},
            ],
            action="CLICK e1",
            raw_action={"op": "CLICK", "target_id": "e1", "value": None},
            latency_ms=12.5,
        )
        self.recorder.record_step(traj_id, transition1)

        # Complete with success
        saved_file = self.recorder.complete_trajectory(
            traj_id=traj_id,
            success=True,
            final_url="https://es.wikipedia.org/wiki/Red_neuronal",
            final_answer="Una red neuronal es un modelo computacional...",
        )

        self.assertTrue(os.path.exists(saved_file))

        # Verify content
        with open(saved_file, encoding="utf-8") as f:
            data = json.loads(f.readline())
            self.assertEqual(data["goal"], "Encontrar definicion de Red Neuronal")
            self.assertTrue(data["success"])
            self.assertEqual(len(data["steps"]), 1)
            self.assertEqual(data["steps"][0]["action"], "CLICK e1")
            self.assertEqual(data["steps"][0]["dom_elements"][0]["id"], "e1")

    def test_failed_trajectory_handling(self):
        traj_id = self.recorder.start_trajectory(goal="Misión imposible", start_url="https://example.com")
        saved_file = self.recorder.complete_trajectory(
            traj_id=traj_id, success=False, final_url="https://example.com/404", final_answer=None
        )
        self.assertTrue(os.path.exists(saved_file))
        with open(saved_file, encoding="utf-8") as f:
            data = json.loads(f.readline())
            self.assertFalse(data["success"])
            self.assertIsNone(data["final_answer"])


if __name__ == "__main__":
    unittest.main()
