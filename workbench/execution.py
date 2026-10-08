"""Trusted routing between owner-host jobs and dedicated guest jobs."""
from __future__ import annotations

import asyncio
import math


class ExecutionRouter:
    def __init__(self, environments, project_info):
        self.environments = environments
        self.projects = project_info
        self.busy = set()

    def environment_id(self, project_id):
        return self.projects.get(project_id, {}).get("environment_id")

    def validate(self, project_id, provider_id):
        environment_id = self.environment_id(project_id)
        if bool(environment_id) != (provider_id == "vm-opencode"):
            raise ValueError("VM projects require vm-opencode; host projects require a host provider")
        if environment_id:
            if environment_id in self.busy:
                raise ValueError("Wait for the environment operation to finish")
            self.environments._ready(environment_id)
        return environment_id

    def launch(self, row, config):
        environment_id = self.validate(row["project_id"], row["provider_id"])
        if environment_id != row.get("environment_id"):
            raise ValueError("Project execution environment changed after submission")
        if not environment_id:
            return None
        argv = self.environments.execution_argv(environment_id, row["id"],
            [*config["argv"], "--", row["task"]], config.get("env", {}),
            math.ceil(row["timeout_seconds"]))
        return argv, self.environments.host_environment(), row["workdir"], "arg"

    async def cancel(self, row):
        return await asyncio.to_thread(self.environments.cancel, row["environment_id"], row["id"])

    def terminal(self, project_id, command_id):
        environment_id = self.environment_id(project_id)
        if not environment_id:
            return None
        if command_id != "shell":
            raise ValueError("VM terminals currently support the shell command only")
        if environment_id in self.busy:
            raise ValueError("Wait for the environment operation to finish")
        # tmux has its own inherited host environment. Pass only the dedicated
        # Lima namespace, rather than allowing it to select a default VM.
        return ["/usr/bin/env", "LIMA_HOME=" + str(self.environments.lima_home),
                *self.environments.terminal_argv(environment_id)]
