"""
Trajectory Recorder for System 1 Web Navigation.

Captures training quadruplets:
  tau = (Goal, Current URL, DOM Elements Matrix, Action, Reward/Success)
for dataset distillation and fine-tuning of specialized SLMs (e.g. Orion-Nav-0.5B).
"""

import json
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

@dataclass
class StepTransition:
    step_index: int
    url: str
    dom_elements: List[Dict[str, Any]]
    action: str
    raw_action: Dict[str, Any]
    latency_ms: float = 0.0
    timestamp: float = field(default_factory=time.time)

@dataclass
class NavigationTrajectory:
    trajectory_id: str
    goal: str
    start_url: str
    steps: List[Dict[str, Any]] = field(default_factory=list)
    success: bool = False
    final_url: Optional[str] = None
    final_answer: Optional[str] = None
    total_latency_ms: float = 0.0
    created_at: float = field(default_factory=time.time)
    completed_at: Optional[float] = None

class TrajectoryRecorder:
    def __init__(self, output_dir: Optional[str] = None):
        if output_dir is None:
            base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            output_dir = os.path.join(base_dir, "data", "trajectories")
        self.output_dir = output_dir
        os.makedirs(self.output_dir, exist_ok=True)
        self._active_trajectories: Dict[str, NavigationTrajectory] = {}

    def start_trajectory(self, goal: str, start_url: str) -> str:
        traj_id = str(uuid.uuid4())[:12]
        traj = NavigationTrajectory(
            trajectory_id=traj_id,
            goal=goal,
            start_url=start_url,
            created_at=time.time()
        )
        self._active_trajectories[traj_id] = traj
        return traj_id

    def record_step(self, traj_id: str, transition: StepTransition) -> None:
        if traj_id not in self._active_trajectories:
            return
        traj = self._active_trajectories[traj_id]
        traj.steps.append(asdict(transition))
        traj.total_latency_ms += transition.latency_ms

    def complete_trajectory(
        self,
        traj_id: str,
        success: bool,
        final_url: Optional[str] = None,
        final_answer: Optional[str] = None
    ) -> str:
        traj = self._active_trajectories.pop(traj_id, None)
        if traj is None:
            traj = NavigationTrajectory(
                trajectory_id=traj_id,
                goal="",
                start_url=""
            )

        traj.success = success
        traj.final_url = final_url
        traj.final_answer = final_answer
        traj.completed_at = time.time()

        filename = "successful_trajectories.jsonl" if success else "failed_trajectories.jsonl"
        filepath = os.path.join(self.output_dir, filename)

        record_dict = asdict(traj)
        with open(filepath, "a", encoding="utf-8") as f:
            f.write(json.dumps(record_dict, ensure_ascii=False) + "\n")

        return filepath
