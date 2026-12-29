"""Controller-side monotonic phase durations. Never record task arguments."""
import json
import time
from ansible.plugins.callback import CallbackBase


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "aggregate"
    CALLBACK_NAME = "shadow_timing"
    CALLBACK_NEEDS_ENABLED = True

    def v2_playbook_on_start(self, playbook):
        self.start = self.tick = time.monotonic_ns()
        self.phase = "admission"
        self.elapsed = {}

    def advance(self, phase):
        now = time.monotonic_ns()
        self.elapsed[self.phase] = self.elapsed.get(self.phase, 0) + now - self.tick
        self.tick, self.phase = now, phase

    def v2_playbook_on_task_start(self, task, is_conditional):
        label = task.get_name().split(" ", 1)[0]
        if label in ("admission", "transfer", "configuration", "install", "activation",
                     "health", "rollback", "cleanup"):
            self.advance(label)

    def v2_playbook_on_stats(self, stats):
        self.advance("done")
        self._display.display("SHADOW_PHASES " + json.dumps(dict(
            schema=1, total_us=(self.tick-self.start)//1000,
            phases_us={k: v//1000 for k, v in self.elapsed.items()},
            failed=bool(stats.failures or stats.dark), restart=False,
            build_us=None, natural_wait_us=None, physical_write_bytes=None), sort_keys=True))
