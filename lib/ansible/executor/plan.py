# (c) 2025 Ansible Project
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from enum import Enum

from ansible import constants as C
from ansible.playbook.block import Block
from ansible.playbook.play import Play
from ansible.playbook.task import Task
from ansible.playbook.task_include import TaskInclude
from ansible.playbook.role_include import IncludeRole
from ansible.playbook.role import Role
from ansible.utils.display import Display

display = Display()


class TaskStatus(Enum):
    PENDING = "pending"
    SKIPPED_TAGS = "skipped_tags"
    SKIPPED_CONDITIONAL = "skipped_conditional"
    DYNAMIC_INCLUDE = "dynamic_include"


@dataclass
class PlanTask:
    task: Task
    status: TaskStatus = TaskStatus.PENDING
    skip_reason: str | None = None
    role_name: str | None = None
    role_path: str | None = None
    is_dynamic_include: bool = False
    include_type: str | None = None
    matched_hosts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, t.Any]:
        return {
            "name": self.task.get_name(),
            "action": self.task.action,
            "status": self.status.value,
            "skip_reason": self.skip_reason,
            "role_name": self.role_name,
            "role_path": self.role_path,
            "is_dynamic_include": self.is_dynamic_include,
            "include_type": self.include_type,
            "tags": self.task.tags,
            "when": self.task.when,
            "loop": self.task.loop is not None,
        }


@dataclass
class PlanBlock:
    block: Block
    tasks: list[PlanTask | PlanBlock] = field(default_factory=list)
    role_name: str | None = None

    def to_dict(self) -> dict[str, t.Any]:
        return {
            "role_name": self.role_name,
            "tasks": [t.to_dict() for t in self.tasks],
        }


@dataclass
class PlayPlan:
    play: Play
    blocks: list[PlanBlock] = field(default_factory=list)
    all_tasks: list[PlanTask] = field(default_factory=list)

    def to_dict(self) -> dict[str, t.Any]:
        return {
            "play_name": self.play.get_name(),
            "hosts": self.play.hosts,
            "blocks": [b.to_dict() for b in self.blocks],
            "all_tasks": [t.to_dict() for t in self.all_tasks],
        }


class PlaybookPlanner:
    def __init__(
        self,
        variable_manager=None,
        loader=None,
        only_tags: list[str] | None = None,
        skip_tags: list[str] | None = None,
    ):
        self.variable_manager = variable_manager
        self.loader = loader
        self.only_tags = only_tags if only_tags is not None else ["all"]
        self.skip_tags = skip_tags if skip_tags is not None else []

    def plan_play(self, play: Play, inventory_hosts: list[str] | None = None) -> PlayPlan:
        play_plan = PlayPlan(play=play)

        all_vars = self._get_play_vars(play)

        setup_block = self._create_plan_block(play, None, all_vars)
        if setup_block.tasks:
            play_plan.blocks.append(setup_block)
            play_plan.all_tasks.extend(self._flatten_tasks(setup_block))

        for block in play.compile():
            plan_block = self._create_plan_block(play, block, all_vars)
            if plan_block.tasks:
                play_plan.blocks.append(plan_block)
                play_plan.all_tasks.extend(self._flatten_tasks(plan_block))

        if inventory_hosts:
            self._assign_matched_hosts(play_plan, inventory_hosts)

        return play_plan

    def _get_play_vars(self, play: Play) -> dict[str, t.Any]:
        if self.variable_manager:
            return self.variable_manager.get_vars(play=play)
        return {}

    def _create_plan_block(
        self, play: Play, block: Block | None, all_vars: dict[str, t.Any]
    ) -> PlanBlock:
        role_name = None
        role_path = None

        if block is not None:
            if block._role:
                role_name = block._role.get_name()
                role_path = block._role._role_path

            if block._parent and hasattr(block._parent, '_role') and block._parent._role:
                if role_name is None:
                    role_name = block._parent._role.get_name()
                    role_path = block._parent._role._role_path

        plan_block = PlanBlock(block=block, role_name=role_name)

        if block is None:
            return plan_block

        def process_task_list(task_list: list[Task | Block]) -> list[PlanTask | PlanBlock]:
            results = []
            for item in task_list:
                if isinstance(item, Block):
                    nested_plan_block = self._create_plan_block(play, item, all_vars)
                    if nested_plan_block.tasks:
                        results.append(nested_plan_block)
                else:
                    plan_task = self._create_plan_task(item, role_name, role_path, all_vars)
                    if plan_task:
                        results.append(plan_task)
            return results

        plan_block.tasks.extend(process_task_list(block.block))
        plan_block.tasks.extend(process_task_list(block.rescue))
        plan_block.tasks.extend(process_task_list(block.always))

        return plan_block

    def _create_plan_task(
        self, task: Task, role_name: str | None, role_path: str | None, all_vars: dict[str, t.Any]
    ) -> PlanTask | None:
        status = TaskStatus.PENDING
        skip_reason = None
        is_dynamic_include = False
        include_type = None

        task_role_name = role_name
        task_role_path = role_path

        if task._role:
            task_role_name = task._role.get_name()
            task_role_path = task._role._role_path

        if isinstance(task, IncludeRole):
            if task.action in C._ACTION_IMPORT_ROLE:
                pass
            elif task.action in C._ACTION_INCLUDE_ROLE:
                is_dynamic_include = True
                include_type = "include_role"
                status = TaskStatus.DYNAMIC_INCLUDE
                skip_reason = "Dynamic include - will be evaluated at runtime"

        elif isinstance(task, TaskInclude):
            if task.action in C._ACTION_IMPORT_TASKS:
                pass
            elif task.action in C._ACTION_INCLUDE_TASKS:
                is_dynamic_include = True
                include_type = "include_tasks"
                status = TaskStatus.DYNAMIC_INCLUDE
                skip_reason = "Dynamic include - will be evaluated at runtime"

        if status != TaskStatus.DYNAMIC_INCLUDE:
            if not task.evaluate_tags(self.only_tags, self.skip_tags, all_vars=all_vars):
                status = TaskStatus.SKIPPED_TAGS
                skip_reason = f"Task tags {task.tags} do not match only_tags={self.only_tags} or match skip_tags={self.skip_tags}"

        return PlanTask(
            task=task,
            status=status,
            skip_reason=skip_reason,
            role_name=task_role_name,
            role_path=task_role_path,
            is_dynamic_include=is_dynamic_include,
            include_type=include_type,
        )

    def _flatten_tasks(self, plan_block: PlanBlock) -> list[PlanTask]:
        tasks = []
        for item in plan_block.tasks:
            if isinstance(item, PlanTask):
                tasks.append(item)
            elif isinstance(item, PlanBlock):
                tasks.extend(self._flatten_tasks(item))
        return tasks

    def _assign_matched_hosts(self, play_plan: PlayPlan, inventory_hosts: list[str]) -> None:
        for plan_task in play_plan.all_tasks:
            plan_task.matched_hosts = inventory_hosts[:]

    def get_all_tasks(self, play_plan: PlayPlan) -> list[PlanTask]:
        return play_plan.all_tasks

    def get_dynamic_includes(self, play_plan: PlayPlan) -> list[PlanTask]:
        return [t for t in play_plan.all_tasks if t.is_dynamic_include]

    def get_skipped_tasks(self, play_plan: PlayPlan) -> list[PlanTask]:
        return [t for t in play_plan.all_tasks if t.status in (TaskStatus.SKIPPED_TAGS, TaskStatus.SKIPPED_CONDITIONAL)]

    def get_role_tasks(self, play_plan: PlayPlan, role_name: str) -> list[PlanTask]:
        return [t for t in play_plan.all_tasks if t.role_name == role_name]
